"""Names of the VU1 programs in the game ELF, in scan_mpg.py order.

How each name is known (addresses in the ELF):
  Material pipelines (0x29ae10, 0x269260 ... 0x26c028) pick from a 4-entry table with
    ((flags & 0x18) | ) >> 2 | flags & 0x20 >> 5  -> bit 0 cull (0x20), bit 1 isometric (0x08), bit 2 lines (0x10).
  The material effect (RpMatFX: 0 none, 1 bump, 2 env, 3 bump+env, 4 dual, 5 UV transform, 6 dual UV transform) picks the
    table itself: 0x266378 adds effect * 16 to the table and calls the effect's handler from 0x3dbed0.
  Skin: pipelines with the bone weight stream (0x3dffd0), bone upload 0x266c20.
  Lightmap 0x267558 (two textures from the lightmap plugin), patch 0x267df0 (patch LOD constants),
  multiPass 0x265820 (pipeline 0x50015: the pass count is at 0x2ff, 5 qwords per pass from 0x300), im2d 0x2d0e08, ptank 0x2442b8 / 0x2476f8 / 0x249468.
"""
PERSP4 = ["Persp", "PerspCull", "Iso", "IsoCull"]
NAMES = {12: "nullStub", 8: "im2dLineFog", 9: "im2dTriangleFog", 10: "im2dLine", 11: "im2dTriangle",
         # ptank cluster pipelines: index 0 fog, 1 no fog, +2 when only part of the tank is live
         2: "ptankVertsFog", 3: "ptankVerts", 0: "ptankVertsPartialFog", 1: "ptankVertsPartial",
         6: "ptankPointsFog", 7: "ptankPoints", 4: "ptankPointsPartialFog", 5: "ptankPointsPartial",
         # ptank quads: +1 vertex colours (0x40/0x40000), +2 four UVs (0x100/0x100000), +4 rotation (0x20/0x20000)
         18: "ptankQuad", 17: "ptankQuadPlat20", 19: "ptankQuadVtxColor", 20: "ptankQuadVtxUv", 21: "ptankQuadVtxColorUv",
         13: "ptankQuadRot", 14: "ptankQuadRotVtxColor", 15: "ptankQuadRotVtxUv", 16: "ptankQuadRotVtxColorUv",
         82: "lightmapPersp", 83: "lightmapPerspCull", 84: "patchPersp", 85: "multiPassTriangles", 86: "multiPassLines",
         25: "plainPerspLine", 24: "plainIsoLine", 47: "skinPerspLine", 46: "skinIsoLine",
         87: "uvTransformPerspLine", 88: "uvTransformIsoLine"}
for family, programs in {
        "plain": (27, 23, 26, 22), "bump": (28, 30, 29, 31), "env": (32, 34, 33, 35), "bumpEnv": (36, 38, 37, 39),
        "dual": (40, 42, 41, 43), "uvTransform": (66, 68, 67, 69), "dualUvTransform": (70, 72, 71, 73),
        "skin": (49, 45, 48, 44), "skinBump": (50, 52, 51, 53), "skinEnv": (54, 56, 55, 57),
        "skinBumpEnv": (58, 60, 59, 61), "skinDual": (62, 64, 63, 65), "skinUvTransform": (74, 76, 75, 77),
        "skinDualUvTransform": (78, 80, 79, 81)}.items():
    for variant, program in zip(PERSP4, programs):
        NAMES[program] = family + variant
assert sorted(NAMES) == list(range(89)) and len(set(NAMES.values())) == 89
