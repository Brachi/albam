"""The axis swap between MT Framework files and Blender.

Files store their geometry in a Y-up frame; Blender's armature is Z-up.
The mod importer (bone frames, file<->Blender matrices) and the animation
keyframe codec (stored joint rotations) need the same conversion, so it is
defined once here.
"""
from mathutils import Matrix

# x stays, file +Y becomes Blender +Z, file +Z becomes Blender -Y.
AXIS_FILE_TO_BLENDER = Matrix(((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)))
