# 3D asset library

Production assets are tracked in `metadata/registry.json` with explicit statuses
(PLANNED -> REFERENCE_GENERATED -> 3D_CONVERSION_PENDING -> MODEL_GENERATED ->
RIGGING_PENDING -> QUALITY_CHECK_PENDING -> QUALITY_CHECK_PASSED -> READY_FOR_BLENDER).
Only READY_FOR_BLENDER assets are used by the renderer. A reference image is not
a finished 3D model. The previous 2D PNG sprite library was removed when the
pipeline moved fully to 3D.
