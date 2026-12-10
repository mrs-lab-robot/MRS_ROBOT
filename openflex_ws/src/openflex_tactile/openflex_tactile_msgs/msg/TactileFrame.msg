uint8 STATUS_OK=0
uint8 STATUS_CONNECTING=1
uint8 STATUS_CALIBRATING=2
uint8 STATUS_DISCONNECTED=3
uint8 STATUS_TIMEOUT=4
uint8 STATUS_ERROR=5

std_msgs/Header header
string sensor_id
string stream_id
uint64 sequence
uint16 rows
uint16 cols
uint8[] raw
float32[] normalized
bool valid
uint8 status
string status_message
float32 frame_rate_hz

# Output matrix orientation and recording ownership.
bool flip_ud
bool flip_lr
bool orientation_confirmed
bool orientation_confirming
bool orientation_locked
string orientation_owner
