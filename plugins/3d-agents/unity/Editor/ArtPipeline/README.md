# ArtPipeline (Unity editor importer)

Installed by `art-export install-unity` into `Assets/Editor/ArtPipeline/` of the Unity project.
It only affects folders delivered by `art-export deliver` (they contain a `<Name>.art.json` sidecar).

| Asset | What it sets |
|---|---|
| Model | Scale 1 with *Use File Scale* and *Bake Axis Conversion* (rotation 0), no cameras or lights, read/write off, mesh optimization, normals, tangents and blendshapes imported, lightmap UVs from Blender (UV2), materials from the material description |
| Rig | Humanoid (avatar created from the model) or Generic from the sidecar; `<Base>@<Clip>.fbx` files reuse the base model's avatar |
| Clips | Names without the `Armature|` prefix, *Loop Time* for the clips declared as loops |
| Hierarchy | `*_Collider` meshes become MeshColliders without a renderer (convex except for architecture and large environment); LODGroup transition heights |
| Materials | URP Lit, with `T_<Asset>_BaseMap`, `_MetallicSmoothness` (smoothness in alpha), `_Normal`, `_Occlusion` and `_Emission` from the same folder |
| Textures | `_Normal` as normal map; `_MetallicSmoothness`, `_Occlusion`, `_Mask` without sRGB; mipmaps; high-quality compression |

Requirements: Unity 2020.1 or newer (for *Bake Axis Conversion*) with the Universal Render Pipeline package.
