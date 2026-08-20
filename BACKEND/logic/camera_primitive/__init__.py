"""camera_primitive — reusable camera input/output primitive for ATLAS."""
from .primitive import (
    start_capture,
    stop_capture,
    ingest_frame,
    get_session,
    list_sessions,
    get_blob,
    build_manifest,
    register_frame_callback,
    CaptureSession,
)
