from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
import base64
from . import DuetDataUpdateCoordinator
from homeassistant.helpers.update_coordinator import CoordinatorEntity
import logging
import io
from PIL import Image

_LOGGER = logging.getLogger(__name__)
from .const import (
    CONF_NAME,
    DOMAIN,
    SENSOR_TYPES,
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
):
    coordinator: DuetDataUpdateCoordinator = hass.data[DOMAIN][config_entry.entry_id][
        "coordinator"
    ]
    device_id = config_entry.entry_id
    assert device_id is not None
    async_add_entities([DuetThumbnailCamera(coordinator, "Thumbnail", device_id)])


class DuetThumbnailCamera(CoordinatorEntity[DuetDataUpdateCoordinator], Camera):
    """A camera to show the Duet3D thumbnail image."""

    _attr_is_streaming = True
    _attr_motion_detection_enabled = False
    _attr_supported_features = CameraEntityFeature.ON_OFF

    def __init__(
        self,
        coordinator: DuetDataUpdateCoordinator,
        camera_name: str,
        device_id: str,
    ) -> None:
        """Initialize a new Duet thumbnail camera."""
        Camera.__init__(self)
        CoordinatorEntity.__init__(self, coordinator)
        self._device_id = device_id
        self._attr_name = f"{coordinator.config_entry.data[CONF_NAME]} {camera_name}"
        self._attr_unique_id = device_id
        self.camera_name = camera_name
        self.last_thumbnail_data = b""
        self.last_image: bytes | None = None

    @property
    def device_info(self):
        """Device info."""
        return self.coordinator.device_info

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        job_thumbnail = self.coordinator.get_sensor_state(
            SENSOR_TYPES[self.camera_name]["json_path"], self.camera_name
        )
        return bool(job_thumbnail)

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return the biggest thumbnail of the current file."""
        thumbnails = self.coordinator.value(self.camera_name)
        if not isinstance(thumbnails, list) or not thumbnails:
            return None
        thumbnail = max(
            (t for t in thumbnails if isinstance(t, dict)),
            key=lambda t: (t.get("width") or 0) * (t.get("height") or 0),
            default=None,
        )
        if thumbnail is None:
            return None
        encoded = thumbnail.get("data")
        if not encoded and thumbnail.get("offset") is not None:
            # RRF standalone does not send the image in the object model:
            # read it from the file with rr_thumbnail (cached per file)
            file_name = self.coordinator.value("File Name")
            if not file_name:
                return None
            encoded = await self.coordinator.async_get_thumbnail(
                file_name, thumbnail["offset"]
            )
        if not encoded:
            return None
        try:
            image = base64.b64decode(encoded)
        except ValueError:
            _LOGGER.debug("Thumbnail is not valid base64")
            return None
        if image == self.last_thumbnail_data:
            return self.last_image
        self.last_thumbnail_data = image
        if image[:4] == b"qoif" or (thumbnail.get("format") or "").lower() == "qoi":
            image = await self.hass.async_add_executor_job(self.convert_qoi_to_jpeg, image)
            self.content_type = "image/jpeg"
        elif image[:8] == b"\x89PNG\r\n\x1a\n":
            self.content_type = "image/png"
        else:
            self.content_type = "image/jpeg"
        self.last_image = image
        return image

    def convert_qoi_to_jpeg(self, qoi_data):
        # Load QOI image from bytes
        qoi_image = Image.open(io.BytesIO(qoi_data)).convert("RGB")
        # Convert QOI image to JPEG format
        with io.BytesIO() as output:
            qoi_image.save(output, format="JPEG")
            return output.getvalue()
