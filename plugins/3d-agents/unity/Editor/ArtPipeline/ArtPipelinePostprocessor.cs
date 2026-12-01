// ==========================================================================================
// 3d-agents — ArtPipeline importer for Unity (URP)
// Installed by `art-export install-unity` into Assets/Editor/ArtPipeline/.
//
// It only touches assets delivered by `art-export deliver`: a folder that contains a
// <Name>.art.json sidecar (written from the export manifest). Everything else in the
// project is imported with Unity's defaults.
// ==========================================================================================

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.AssetImporters;
using UnityEngine;

namespace ArtPipeline
{
    /// <summary>The sidecar written by art-export (subset of the export manifest).</summary>
    [Serializable]
    public class ArtManifest
    {
        public string asset_id;
        public string base_name;
        public string @class;
        public bool skinned;
        public bool humanoid;
        public bool uv2;
        public string[] loops = Array.Empty<string>();
        public int[] lods = Array.Empty<int>();
        public string[] colliders = Array.Empty<string>();
    }

    /// <summary>Import settings for models, animations, materials and textures delivered by 3d-agents.</summary>
    public class ArtPipelinePostprocessor : AssetPostprocessor
    {
        const string UrpLit = "Universal Render Pipeline/Lit";

        // Classes whose collider meshes stay concave (static world geometry).
        static readonly HashSet<string> StaticClasses = new HashSet<string> { "architecture_module", "environment_large" };

        // Screen-relative heights where each LOD level ends (LOD0, LOD1, ...); the last one culls.
        static readonly float[] LodHeights = { 0.5f, 0.25f, 0.1f, 0.03f, 0.01f };

        // ----------------------------------------------------------------------------------
        // Sidecar
        // ----------------------------------------------------------------------------------

        /// <summary>The sidecar for an asset path: <Base>.art.json next to it (Base is the part before '@' for clip files).</summary>
        static ArtManifest FindManifest(string path)
        {
            var dir = Path.GetDirectoryName(path);
            if (string.IsNullOrEmpty(dir)) return null;
            var name = Path.GetFileNameWithoutExtension(path);
            var at = name.IndexOf('@');
            var baseName = at >= 0 ? name.Substring(0, at) : name;
            var sidecar = Path.Combine(dir, baseName + ".art.json");
            if (!File.Exists(sidecar))
            {
                // Textures do not share the model's base name: use the folder's sidecar if there is exactly one.
                var all = Directory.GetFiles(dir, "*.art.json");
                if (all.Length != 1) return null;
                sidecar = all[0];
            }
            try
            {
                return JsonUtility.FromJson<ArtManifest>(File.ReadAllText(sidecar));
            }
            catch (Exception e)
            {
                Debug.LogWarning($"ArtPipeline: cannot read {sidecar}: {e.Message}");
                return null;
            }
        }

        /// <summary>Clip name without the "Armature|" prefix Blender's FBX exporter adds to takes.</summary>
        static string CleanClipName(string name)
        {
            var bar = name.LastIndexOf('|');
            return bar >= 0 ? name.Substring(bar + 1) : name;
        }

        // ----------------------------------------------------------------------------------
        // Models
        // ----------------------------------------------------------------------------------

        void OnPreprocessModel()
        {
            var manifest = FindManifest(assetPath);
            if (manifest == null) return;
            var importer = (ModelImporter)assetImporter;

            // 1 Blender unit = 1 m, rotation 0: the export uses -Z forward / Y up and Unity bakes the axis conversion.
            importer.globalScale = 1f;
            importer.useFileScale = true;
            importer.bakeAxisConversion = true;
            importer.importCameras = false;
            importer.importLights = false;
            importer.importVisibility = false;
            importer.isReadable = false;
            importer.optimizeMeshPolygons = true;
            importer.optimizeMeshVertices = true;
            importer.meshCompression = ModelImporterMeshCompression.Off;
            // Normals and tangents come from Blender, matching its normal-map bakes (MikkTSpace).
            importer.importNormals = ModelImporterNormals.Import;
            importer.importTangents = ModelImporterTangents.Import;
            importer.importBlendShapes = manifest.skinned;
            // Lightmap UVs come from Blender (UV2) when the asset has them.
            importer.generateSecondaryUV = false;
            importer.materialImportMode = ModelImporterMaterialImportMode.ImportViaMaterialDescription;

            if (!manifest.skinned)
            {
                importer.animationType = ModelImporterAnimationType.None;
                importer.importAnimation = false;
                return;
            }

            importer.animationType = manifest.humanoid ? ModelImporterAnimationType.Human : ModelImporterAnimationType.Generic;
            var clipFile = Path.GetFileNameWithoutExtension(assetPath).Contains("@");
            if (clipFile)
            {
                // <Base>@<Clip>.fbx reuses the base model's avatar.
                var basePath = Path.Combine(Path.GetDirectoryName(assetPath) ?? "", manifest.base_name + ".fbx").Replace('\\', '/');
                var avatar = AssetDatabase.LoadAllAssetsAtPath(basePath).OfType<Avatar>().FirstOrDefault();
                if (avatar != null)
                {
                    importer.avatarSetup = ModelImporterAvatarSetup.CopyFromOther;
                    importer.sourceAvatar = avatar;
                }
                else
                {
                    Debug.LogWarning($"ArtPipeline: {basePath} has no avatar yet; reimport {assetPath} after it.");
                }
            }
            else
            {
                importer.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
            }
        }

        void OnPreprocessAnimation()
        {
            var manifest = FindManifest(assetPath);
            if (manifest == null || !manifest.skinned) return;
            var importer = (ModelImporter)assetImporter;
            var loops = new HashSet<string>(manifest.loops ?? Array.Empty<string>());
            var clips = importer.defaultClipAnimations;
            foreach (var clip in clips)
            {
                clip.name = CleanClipName(clip.takeName);
                clip.loopTime = loops.Contains(clip.name);
                clip.loopPose = false;
            }
            importer.clipAnimations = clips;
        }

        void OnPostprocessModel(GameObject root)
        {
            var manifest = FindManifest(assetPath);
            if (manifest == null) return;

            // *_Collider meshes become MeshColliders without a renderer.
            var convex = !StaticClasses.Contains(manifest.@class ?? "");
            foreach (var transform in root.GetComponentsInChildren<Transform>(true))
            {
                if (!transform.name.Contains("_Collider")) continue;
                var filter = transform.GetComponent<MeshFilter>();
                if (filter == null || filter.sharedMesh == null) continue;
                var collider = transform.gameObject.AddComponent<MeshCollider>();
                collider.sharedMesh = filter.sharedMesh;
                collider.convex = convex;
                var renderer = transform.GetComponent<MeshRenderer>();
                if (renderer != null) UnityEngine.Object.DestroyImmediate(renderer);
                UnityEngine.Object.DestroyImmediate(filter);
            }

            // Unity builds the LODGroup from the _LODn names; set the transition heights.
            var group = root.GetComponent<LODGroup>();
            if (group != null)
            {
                var lods = group.GetLODs();
                for (var i = 0; i < lods.Length; i++)
                {
                    lods[i].screenRelativeTransitionHeight = LodHeights[Math.Min(i, LodHeights.Length - 1)];
                }
                group.SetLODs(lods);
                group.RecalculateBounds();
            }
            else if (manifest.lods != null && manifest.lods.Length > 1)
            {
                Debug.LogWarning($"ArtPipeline: {assetPath} declares {manifest.lods.Length} LODs but Unity built no LODGroup; check the _LODn names.");
            }
        }

        // ----------------------------------------------------------------------------------
        // Materials: URP Lit from the M_* / T_* naming
        // ----------------------------------------------------------------------------------

        void OnPreprocessMaterialDescription(MaterialDescription description, Material material, AnimationClip[] clips)
        {
            if (FindManifest(assetPath) == null) return;
            var shader = Shader.Find(UrpLit);
            if (shader == null)
            {
                Debug.LogError("ArtPipeline: URP Lit shader not found; is the Universal Render Pipeline installed?");
                return;
            }
            material.shader = shader;
            var folder = Path.GetDirectoryName(assetPath)?.Replace('\\', '/') ?? "";
            var stem = description.materialName.StartsWith("M_") ? description.materialName.Substring(2) : description.materialName;

            var baseMap = FindTexture(folder, stem, "BaseMap");
            if (baseMap != null) material.SetTexture("_BaseMap", baseMap);
            material.SetColor("_BaseColor", Color.white);

            var metallic = FindTexture(folder, stem, "MetallicSmoothness");
            if (metallic != null)
            {
                material.SetTexture("_MetallicGlossMap", metallic);
                material.SetFloat("_SmoothnessTextureChannel", 0f); // Smoothness in the metallic map's alpha.
                material.SetFloat("_Smoothness", 1f);
                material.EnableKeyword("_METALLICSPECGLOSSMAP");
            }

            var normal = FindTexture(folder, stem, "Normal");
            if (normal != null)
            {
                material.SetTexture("_BumpMap", normal);
                material.EnableKeyword("_NORMALMAP");
            }

            var occlusion = FindTexture(folder, stem, "Occlusion");
            if (occlusion != null)
            {
                material.SetTexture("_OcclusionMap", occlusion);
                material.EnableKeyword("_OCCLUSIONMAP");
            }

            var emission = FindTexture(folder, stem, "Emission");
            if (emission != null)
            {
                material.SetTexture("_EmissionMap", emission);
                material.SetColor("_EmissionColor", Color.white);
                material.EnableKeyword("_EMISSION");
                material.globalIlluminationFlags = MaterialGlobalIlluminationFlags.BakedEmissive;
            }
        }

        /// <summary>T_<stem>_<map>, else T_<first part of stem>_<map> (M_Sword_Blade → T_Sword_Blade_* or T_Sword_*).</summary>
        static Texture2D FindTexture(string folder, string stem, string map)
        {
            var candidates = new List<string> { stem };
            var underscore = stem.IndexOf('_');
            if (underscore > 0) candidates.Add(stem.Substring(0, underscore));
            foreach (var candidate in candidates)
            {
                foreach (var extension in new[] { ".png", ".tga", ".exr", ".tif" })
                {
                    var texture = AssetDatabase.LoadAssetAtPath<Texture2D>($"{folder}/T_{candidate}_{map}{extension}");
                    if (texture != null) return texture;
                }
            }
            return null;
        }

        // ----------------------------------------------------------------------------------
        // Textures
        // ----------------------------------------------------------------------------------

        void OnPreprocessTexture()
        {
            if (FindManifest(assetPath) == null) return;
            var importer = (TextureImporter)assetImporter;
            var name = Path.GetFileNameWithoutExtension(assetPath);
            importer.mipmapEnabled = true;
            importer.textureCompression = TextureImporterCompression.CompressedHQ;
            importer.isReadable = false;
            if (name.EndsWith("_Normal"))
            {
                importer.textureType = TextureImporterType.NormalMap;
                importer.sRGBTexture = false;
            }
            else if (name.EndsWith("_MetallicSmoothness") || name.EndsWith("_Occlusion") || name.EndsWith("_Mask"))
            {
                importer.textureType = TextureImporterType.Default;
                importer.sRGBTexture = false;
            }
            else
            {
                importer.textureType = TextureImporterType.Default;
                importer.sRGBTexture = true;
            }
        }
    }
}
