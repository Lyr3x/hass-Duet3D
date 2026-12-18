"""Constants for the Duet3D integration."""
from homeassistant.const import (
    UnitOfTemperature,
)

DOMAIN = "duet3d"

DEFAULT_NAME = "Duet3D"
CONF_NAME = "name"
CONF_NUMBER_OF_TOOLS = "number_of_tools"
CONF_BED = "bed"
CONF_LIGHT = "light"
CONF_STANDALONE = "standalone"
ATTR_GCODE = "gcode"
CONF_SBC_API = "/machine"
CONF_SBC_STATUS_PATH = "/status"
CONF_SBC_GCODE_PATH = "/code"
CONF_JSON_HEADER = {"CONTENT_TYPE": "CONTENT_TYPE_JSON"}
CONF_TEXT_PLAIN_HEADER = {"Content-Type": "text/plain"}
CONF_STANDALONE_API = "/rr_model"
CONF_STANDALONE_GCODE_PATH = "/rr_gcode"
CONF_BASE_URL = "base_url"
SERVICE_SEND_GCODE = "send_code"
CONF_INTERVAL = "update_interval"
# Standalone: one rr_model request per group instead of one per sensor.
# d99 = full depth, v = verbose fields, n = keep nulls (same values as
# the old per-sensor requests).
STANDALONE_MODEL_KEYS = ("state", "job", "heat", "move.axes")
STANDALONE_MODEL_FLAGS = "d99vn"

SENSOR_TYPES = {
    "Bed Temperatures": {
        "json_path": "status.heat.heaters[0]",
        "unit": "UnitOfTemperature.CELSIUS",
        "icon": "mdi:thermometer",
    },
    "Tool Temperatures": {
        "json_path": "status.heat.heaters",
        "unit": "UnitOfTemperature.CELSIUS",
        "icon": "mdi:thermometer",
    },
    "Current State": {
        "json_path": "status.state.status",
        "unit": None,
        "icon": "mdi:printer-3d",
    },
    "Time Remaining": {
        "json_path": "status.job.timesLeft.file",
        "unit": "min",
        "icon": "mdi:clock-end",
    },
    "Time Elapsed": {
        "json_path": "status.job.duration",
        "unit": "min",
        "icon": "mdi:clock-start",
    },
    "Progress": {
        "json_path": "status.job.file.filament",
        "unit": "%",
        "icon": "mdi:clock-end",
    },
    "Filament Extrusion": {"json_path": "status.job.rawExtrusion"},
    "Position": {
        "json_path": "status.move.axes",
        "axes": ["X", "Y", "Z"],
        "unit": "mm,mm,mm",
        "icon": "mdi:axis-x-arrow",
    },
    "Thumbnail": {"json_path": "status.job.file.thumbnails", "icon": "mdi:picture"},
    "Current Layer": {"json_path": "status.job.layer"},
    "Total Layers": {"json_path": "status.job.file.numLayers"},
    "File Name": {"json_path": "status.job.file.fileName"},
    # Digital twin (v0.2.0)
    "File Position": {"json_path": "status.job.filePosition"},
    "File Size": {"json_path": "status.job.file.size"},
    "Last File Aborted": {"json_path": "status.job.lastFileAborted"},
    "Last File Cancelled": {"json_path": "status.job.lastFileCancelled"},
    "Display Message": {"json_path": "status.state.displayMessage"},
}

# States where a print job is running (for events and buttons)
JOB_STATES = {
    "processing",
    "simulating",
    "pausing",
    "paused",
    "resuming",
    "cancelling",
    "changingTool",
}
# While a job runs, refresh at most every PRINTING_INTERVAL seconds so the
# position / progress follow the print (4 small requests: fine for a Duet 2)
PRINTING_INTERVAL = 5
EVENT_PRINT_STARTED = "duet3d_print_started"
EVENT_PRINT_FINISHED = "duet3d_print_finished"
EVENT_PRINT_FAILED = "duet3d_print_failed"

PRINTER_STATUS = {
    "starting",
    "simulating",
    "processing",
    "idle",
    "cancelling",
    "busy",
    "disconnected",
    "resuming",
    "halted",
    "changingTool",
    "off",
    "paused",
    "pausing",
    "updating",
}
