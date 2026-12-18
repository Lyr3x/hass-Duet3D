"""Support for monitoring Duet 3D printers."""
import logging
import voluptuous as vol
import aiohttp
import asyncio
import homeassistant.helpers.config_validation as cv
from homeassistant.core import HomeAssistant, callback
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import slugify as util_slugify
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import homeassistant.util.dt as dt_util
from typing import cast
from yarl import URL

from datetime import timedelta


from .services import async_register_services

from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_SSL,
    Platform,
    CONF_PASSWORD
)
from .const import (
    CONF_NUMBER_OF_TOOLS,
    CONF_SBC_STATUS_PATH,
    CONF_SBC_API,
    CONF_STANDALONE_API,
    CONF_STANDALONE,
    CONF_BED,
    DOMAIN,
    CONF_INTERVAL,
    SENSOR_TYPES,
    CONF_JSON_HEADER,
    STANDALONE_MODEL_KEYS,
    STANDALONE_MODEL_FLAGS,
    CONF_STANDALONE_GCODE_PATH,
    CONF_SBC_GCODE_PATH,
    CONF_TEXT_PLAIN_HEADER,
    JOB_STATES,
    PRINTING_INTERVAL,
    EVENT_PRINT_STARTED,
    EVENT_PRINT_FINISHED,
    EVENT_PRINT_FAILED,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.LIGHT,
    Platform.CAMERA,
]


def _first_str(value):
    """RRF returns boards[].x as a list (one item per board): keep the main board."""
    if isinstance(value, list):
        value = value[0] if value else None
    return None if value is None else str(value)


_MISSING = object()


def _walk(data, path):
    """Follow a dotted path like 'heaters[0].current' inside data."""
    if not path:
        return data
    for element in path.split("."):
        if data is None:
            return None
        if "[" in element:
            name, index = element[:-1].split("[")
            if name:
                if not isinstance(data, dict) or name not in data:
                    return None
                data = data[name]
            if not isinstance(data, list):
                return None
            index = int(index)
            if index >= len(data):
                return None
            data = data[index]
        else:
            if not isinstance(data, dict) or element not in data:
                return None
            data = data[element]
    return data


def _extract_from_model(model, path):
    """Find path ('job.file.numLayers') in the grouped rr_model answers."""
    best = None
    for key in model:
        if (path == key or path.startswith(key + ".") or path.startswith(key + "[")) and (
            best is None or len(key) > len(best)
        ):
            best = key
    if best is None:
        return _MISSING
    rest = path[len(best):]
    if rest.startswith("."):
        rest = rest[1:]
    elif rest.startswith("["):
        rest = rest  # e.g. key 'move.axes' + '[0]'
    return _walk(model[best], rest)


def has_all_unique_names(value):
    """Validate that printers have an unique name."""
    names = [util_slugify(printer["name"]) for printer in value]
    vol.Schema(vol.Unique())(names)
    return value


def ensure_valid_path(value):
    """Validate the path, ensuring it starts and ends with a /."""
    vol.Schema(cv.string)(value)
    if value[0] != "/":
        value = "/" + value
    if value[-1] != "/":
        value += "/"
    return value


async def options_update_listener(hass: HomeAssistant, config_entry: ConfigEntry):
    """Handle options update."""
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_setup(hass, config):
    """Legacy way to set up Duet3D component from YAML."""
    return True


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    """Set up Duet3D component from a config entry."""
    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {}

    try:
        coordinator = DuetDataUpdateCoordinator(
            hass, config_entry, config_entry.data[CONF_INTERVAL]
        )
        if config_entry.data[CONF_STANDALONE]:
            _LOGGER.debug("Using standalone mode")
            try:
                firmwareVersion = await coordinator.get_status(
                    "boards[].firmwareVersion"
                )
                coordinator.firmware_version = _first_str(firmwareVersion.get("result"))

                board_model = await coordinator.get_status("boards[].name")
                coordinator.board_model = _first_str(board_model.get("result"))
            except (KeyError, TypeError, AttributeError):
                _LOGGER.warning("Could not read board model / firmware version")
        else:
            coordinator.data["status"] = await coordinator.get_status()
            coordinator.firmware_version = coordinator.get_value_from_json(
                coordinator.data["status"],
                "boards",
                "software",
                "firmwareVersion",
                None,
            )
            coordinator.board_model = coordinator.get_value_from_json(
                coordinator.data["status"], "boards", "software", "model", None
            )

    except UpdateFailed as err:
        raise ConfigEntryNotReady(str(err)) from err
    # Fetch data once before creating entities so they start with real values
    await coordinator.async_config_entry_first_refresh()
    coordinator.track_print_events()
    hass.data[DOMAIN][config_entry.entry_id] = {"coordinator": coordinator}

    # register Duet3D API services
    async_register_services(hass, config_entry)

    # digital twin: the card downloads the toolpath here (HA login required)
    if not hass.data[DOMAIN].get("toolpath_view"):
        from .views import DuetToolpathView

        hass.http.register_view(DuetToolpathView())
        hass.data[DOMAIN]["toolpath_view"] = True

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)
    config_entry.async_on_unload(config_entry.add_update_listener(update_listener))
    return True


async def update_listener(hass, entry):
    """Handle options update."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
        if coordinator._toolpath_task and not coordinator._toolpath_task.done():
            coordinator._toolpath_task.cancel()
        await coordinator.async_disconnect()
        del hass.data[DOMAIN][entry.entry_id]
    return unload_ok


class DuetDataUpdateCoordinator(DataUpdateCoordinator):
    def __init__(
        self, hass: HomeAssistant, config_entry: ConfigEntry, interval: int
    ) -> None:
        """Initialize Duet3D API and set headers needed later."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"duet3d-{config_entry.entry_id}",
            update_interval=timedelta(seconds=interval),
        )
        self.data = {"status": None, "last_read_time": None}
        self.interval = interval
        self.config_entry = config_entry
        self.status_last_reading = {}
        self.printer_online = False
        self.status_error_logged = False
        self.number_of_tools = self.config_entry.data[CONF_NUMBER_OF_TOOLS]
        self.bed = self.config_entry.data[CONF_BED]
        self.base_url = "http{0}://{1}:{2}".format(
                "s" if self.config_entry.data[CONF_SSL] else "",
                config_entry.data[CONF_HOST],
                config_entry.data[CONF_PORT]
        )
        
        # Standalone login: rr_connect once, then reuse the session key;
        # log in again only when the board answers 401 (session expired).
        self.password = ""
        self.session_key = None
        self.logged_in = False
        self.session = async_get_clientsession(hass, verify_ssl=False)
        if self.config_entry.data[CONF_STANDALONE]:
            self.status_api_url = self.base_url+CONF_STANDALONE_API
            self.password = config_entry.data.get(CONF_PASSWORD, "") or ""
        else:
            self.status_api_url = "http{0}://{1}:{2}{3}{4}".format(
                "s" if self.config_entry.data[CONF_SSL] else "",
                config_entry.data[CONF_HOST],
                config_entry.data[CONF_PORT],
                CONF_SBC_API,
                CONF_SBC_STATUS_PATH,
            )
        self.firmware_version = None
        self.board_model = None
        self.status_data = {}
        self.thumbnail_cache = {}
        # digital twin: toolpath of the current job file
        self.toolpath_file = None
        self.toolpath_status = "none"  # none / loading / ready / error
        self.toolpath_data = None
        self.toolpath_profile = None
        self._toolpath_task = None
        self._last_state = None
        self._last_file = None


    def get_tools(self):
        """Get the list of tools that temperature is monitored on."""
        tools = []
        if self.number_of_tools > 0:
            # tools start at 1 bed is 0
            for tool_number in range(1, self.number_of_tools + 1):
                tools.append(tool_number)  #'tool' + str(tool_number))
        if self.bed:
            tools.append("bed")
        if not self.bed and self.number_of_tools == 0:
            temps = self.status_last_reading[0].get("temperature")
            if temps is not None:
                tools = temps.keys()
        return tools

    def _headers(self):
        headers = dict(CONF_JSON_HEADER)
        if self.session_key is not None:
            headers["X-Session-Key"] = str(self.session_key)
        return headers

    async def _login(self):
        """rr_connect with the board password (standalone only)."""
        self.session_key = None
        async with self.session.get(
            f"{self.base_url}/rr_connect",
            params={"password": self.password},
            headers=CONF_JSON_HEADER,
        ) as response:
            response.raise_for_status()
            try:
                answer = await response.json(content_type=None)
            except ValueError:
                answer = {}
        err = answer.get("err", 0) if isinstance(answer, dict) else 0
        if err == 1:
            raise UpdateFailed("Duet3D board refused the password")
        if err == 2:
            raise UpdateFailed("Duet3D board has no free session")
        if isinstance(answer, dict):
            self.session_key = answer.get("sessionKey")
        self.logged_in = True

    async def _get_json(self, url, params=None):
        """GET a JSON document, logging in first / again on 401 if needed."""
        for attempt in range(2):
            if self.password and not self.logged_in:
                await self._login()
            async with self.session.get(
                url, params=params, headers=self._headers()
            ) as response:
                if response.status == 401 and self.password and attempt == 0:
                    self.logged_in = False
                    continue
                response.raise_for_status()
                return await response.json(content_type=None)
        return None

    async def async_disconnect(self):
        """Free the board session (the Duet 2 only has a few)."""
        if not (self.password and self.logged_in):
            return
        try:
            async with asyncio.timeout(5):
                async with self.session.get(
                    f"{self.base_url}/rr_disconnect", headers=self._headers()
                ):
                    pass
        except (aiohttp.ClientError, TimeoutError):
            pass
        self.logged_in = False
        self.session_key = None

    async def get_status(self, key=None, flags=None):
        """Send a get request, and return the response as a dict.

        Connection problems raise UpdateFailed without logging: the
        DataUpdateCoordinator logs the first failure once, stays quiet while
        the printer is off, and logs once when it comes back.
        """
        params = None
        if self.config_entry.data[CONF_STANDALONE]:
            params = {"key": key}
            if flags:
                params["flags"] = flags
        _LOGGER.debug("URL: %s params: %s", self.status_api_url, params)

        try:
            async with asyncio.timeout(10):
                data = await self._get_json(self.status_api_url, params)
        except aiohttp.ClientResponseError as err:
            # Never put the URL in the message: it may contain the password
            self.printer_online = False
            self.logged_in = False
            raise UpdateFailed(
                f"Duet3D board at {self.base_url} answered HTTP {err.status}"
            ) from None
        except (aiohttp.ClientError, TimeoutError) as err:
            if self.printer_online:
                _LOGGER.debug("Duet3D board went offline: %s", err)
            self.printer_online = False
            self.logged_in = False
            raise UpdateFailed(
                f"Duet3D board unreachable at {self.base_url}: {err or type(err).__name__}"
            ) from err

        self.status_last_reading = data
        self.printer_online = True
        return data

    async def _async_update_data(self):
        """Update printer data via API"""
        if self.config_entry.data[CONF_STANDALONE]:
            # A few grouped requests instead of one per sensor
            model = {}
            for key in STANDALONE_MODEL_KEYS:
                answer = await self.get_status(key, STANDALONE_MODEL_FLAGS)
                model[key] = answer.get("result") if isinstance(answer, dict) else None
            status_data = {}
            for sensor_name, sensor_info in SENSOR_TYPES.items():
                path = sensor_info["json_path"].replace("status.", "", 1)
                value = _extract_from_model(model, path)
                status_data[sensor_name] = "" if value is _MISSING else value
            self.status_data = status_data
            return {"status": self.status_data, "last_read_time": dt_util.utcnow()}
        else:
            printer_status = await self.get_status()
            if printer_status is not None:
                return {"status": printer_status, "last_read_time": dt_util.utcnow()}

    def value(self, sensor_name):
        """Value of a SENSOR_TYPES entry, in standalone and SBC mode."""
        value = self.get_sensor_state(
            SENSOR_TYPES[sensor_name]["json_path"], sensor_name
        )
        return None if value == "" else value

    def track_print_events(self):
        """Fire duet3d_print_started / finished / failed on state changes."""
        self._last_state = self.value("Current State")
        self._adjust_interval(self._last_state)
        self._async_maybe_load_toolpath(self._last_state, self.value("File Name"))
        self._last_file = self.value("File Name")
        self.config_entry.async_on_unload(
            self.async_add_listener(self._async_check_print_events)
        )

    @callback
    def _async_check_print_events(self):
        if not self.last_update_success or not self.data:
            return
        state = self.value("Current State")
        self._adjust_interval(state)
        self._async_maybe_load_toolpath(state, self.value("File Name"))
        file_name = self.value("File Name") or self._last_file
        previous = self._last_state
        self._last_state = state
        if file_name:
            self._last_file = file_name
        if state is None or previous is None or state == previous:
            return
        data = {
            "entry_id": self.config_entry.entry_id,
            "name": self.config_entry.data[CONF_NAME],
            "file": file_name,
        }
        if previous not in JOB_STATES and state in ("processing", "simulating"):
            self.hass.bus.async_fire(EVENT_PRINT_STARTED, data)
        elif previous in JOB_STATES and state not in JOB_STATES:
            if self.value("Last File Cancelled"):
                self.hass.bus.async_fire(EVENT_PRINT_FAILED, {**data, "reason": "cancelled"})
            elif self.value("Last File Aborted"):
                self.hass.bus.async_fire(EVENT_PRINT_FAILED, {**data, "reason": "aborted"})
            else:
                self.hass.bus.async_fire(EVENT_PRINT_FINISHED, data)

    def _adjust_interval(self, state):
        """Faster refresh while printing, configured interval otherwise."""
        interval = self.interval
        if state in JOB_STATES:
            interval = min(interval, PRINTING_INTERVAL)
        if self.update_interval != timedelta(seconds=interval):
            self.update_interval = timedelta(seconds=interval)

    @callback
    def _async_maybe_load_toolpath(self, state, file_name):
        """Download + parse the job file once per job (background task)."""
        if state not in JOB_STATES or not file_name:
            return
        if file_name == self.toolpath_file and self.toolpath_status in ("loading", "ready"):
            return
        if self._toolpath_task and not self._toolpath_task.done():
            self._toolpath_task.cancel()
        self.toolpath_file = file_name
        self.toolpath_status = "loading"
        self.toolpath_data = None
        self.toolpath_profile = None
        self._toolpath_task = self.config_entry.async_create_background_task(
            self.hass, self._async_load_toolpath(file_name), "duet3d toolpath"
        )

    async def _async_download(self, file_name) -> bytes:
        """Read a file of the board (G-code files can be a few MB)."""
        if self.config_entry.data[CONF_STANDALONE]:
            url = self.base_url + "/rr_download"
            params = {"name": file_name}
        else:
            path = file_name.split(":", 1)[-1].lstrip("/")
            url = f"{self.base_url}{CONF_SBC_API}/file/{path}"
            params = None
        for attempt in range(2):
            if self.password and not self.logged_in:
                await self._login()
            async with self.session.get(
                url, params=params, headers=self._headers()
            ) as response:
                if response.status == 401 and self.password and attempt == 0:
                    self.logged_in = False
                    continue
                response.raise_for_status()
                return await response.read()
        raise aiohttp.ClientError("Unauthorized")

    async def _async_load_toolpath(self, file_name):
        from .toolpath import build_toolpath

        try:
            async with asyncio.timeout(600):
                data = await self._async_download(file_name)
            toolpath, profile = await self.hass.async_add_executor_job(
                build_toolpath, data, file_name
            )
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - never break the integration
            _LOGGER.warning("Could not build the toolpath of %s: %s", file_name, err)
            if self.toolpath_file == file_name:
                self.toolpath_status = "error"
                self.async_update_listeners()
            return
        if self.toolpath_file == file_name:
            self.toolpath_data = toolpath
            self.toolpath_profile = profile
            self.toolpath_status = "ready"
            _LOGGER.debug("Toolpath of %s ready (%d bytes)", file_name, len(toolpath))
            self.async_update_listeners()

    async def async_send_gcode(self, code: str):
        """Send G-code (standalone: rr_gcode with the shared session)."""
        try:
            async with asyncio.timeout(10):
                if self.config_entry.data[CONF_STANDALONE]:
                    await self._get_json(
                        self.base_url + CONF_STANDALONE_GCODE_PATH, {"gcode": code}
                    )
                else:
                    async with self.session.post(
                        self.base_url + CONF_SBC_API + CONF_SBC_GCODE_PATH,
                        data=code,
                        headers=CONF_TEXT_PLAIN_HEADER,
                    ) as response:
                        response.raise_for_status()
        except (TimeoutError, aiohttp.ClientError) as error:
            self.logged_in = False
            raise HomeAssistantError(
                f"Error sending G-code to the Duet3D board at {self.base_url}: {error}"
            ) from error

    async def async_get_thumbnail(self, file_name, offset):
        """Read one file thumbnail with rr_thumbnail (standalone)."""
        cache_key = (file_name, offset)
        if cache_key in self.thumbnail_cache:
            return self.thumbnail_cache[cache_key]
        chunks = []
        next_offset = offset
        try:
            async with asyncio.timeout(30):
                for _ in range(200):  # safety: ~200 chunks max
                    answer = await self._get_json(
                        self.base_url + "/rr_thumbnail",
                        {"name": file_name, "offset": str(next_offset)},
                    )
                    if not isinstance(answer, dict) or answer.get("err", 0):
                        return None
                    chunks.append(answer.get("data") or "")
                    next_offset = answer.get("next", 0)
                    if not next_offset:
                        break
        except (TimeoutError, aiohttp.ClientError) as error:
            _LOGGER.debug("Could not read thumbnail: %s", error)
            return None
        data = "".join(chunks)
        # keep only the thumbnails of the current file
        self.thumbnail_cache = {cache_key: data}
        return data

    def get_sensor_state(self, json_path=None, sensor_name=None):
        if self.config_entry.data[CONF_STANDALONE]:
            if self.data["status"] is not None and sensor_name in self.data["status"]:
                return self.data["status"][sensor_name]
        else:
            return self.get_json_value_by_path(json_path)

    def get_json_value_by_path(self, json_path):
        if json_path is None:
            raise UpdateFailed()
        # convert the JSON response to a dictionary object
        json_data = self.data
        # split the JSON path on period separator and iterate over the path elements
        for path_element in json_path.split("."):
            # if the current path element contains an array index
            if "[" in path_element:
                list_name, index_str = path_element[:-1].split("[")
                # get the value at the specified index in the list
                json_data = json_data[list_name][int(index_str)]
            else:
                # otherwise, access the object property with the current path element
                if path_element not in json_data:
                    return None
                json_data = json_data[path_element]
        return json_data

    @property
    def device_info(self) -> DeviceInfo:
        """Device info."""
        unique_id = cast(str, self.config_entry.unique_id)
        configuration_url = URL.build(
            scheme=self.config_entry.data[CONF_SSL] and "https" or "http",
            host=self.config_entry.data[CONF_HOST],
            port=self.config_entry.data[CONF_PORT],
        )

        return DeviceInfo(
            identifiers={(DOMAIN, unique_id)},
            manufacturer="Duet3D",
            name=self.config_entry.data[CONF_NAME],
            model=self.board_model,
            sw_version=self.firmware_version,
            configuration_url=str(configuration_url),
        )

    def get_value_from_json(self, json_dict, end_point, sensor_type, group, tool):
        """Return the value for sensor_type from the JSON."""
        if end_point == "boards":
            if group == "firmwareVersion":
                return json_dict[end_point][0]["firmwareVersion"]
            if group == "model":
                return json_dict[end_point][0]["shortName"]
