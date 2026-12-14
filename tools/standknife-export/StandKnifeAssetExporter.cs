#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;

/// <summary>
/// Exports the actual weapon renderers configured on the StandKnife
/// PlayerController prefab, including their mesh, transform and skin slots.
/// Run in the original Unity 2019.4 project:
/// Tools > TOKYONIX > Export StandKnife assets.
/// </summary>
public static class StandKnifeAssetExporter
{
    [Serializable] private class MaterialRecord
    {
        public string name, source, shader, baseColor;
        public float metallic, smoothness;
        public string mainTexture, normalTexture, metallicTexture, occlusionTexture, emissionTexture;
    }
    [Serializable] private class RendererRecord
    {
        public string objectName, hierarchyPath, mesh, sourceMesh;
        public float[] localPosition, localRotation, localScale, rootLocalMatrix;
        public List<string> defaultMaterials = new List<string>();
    }
    [Serializable] private class SkinRecord { public int index; public string material, source; }
    [Serializable] private class WeaponRecord
    {
        public string name;
        public List<RendererRecord> renderers = new List<RendererRecord>();
        public List<SkinRecord> skins = new List<SkinRecord>();
    }
    [Serializable] private class MeshRecord
    {
        public string name, obj, source;
        public int vertices, subMeshes;
    }
    [Serializable] private class ExportManifest
    {
        public string sourceProject = "StandKnife";
        public string unityVersion;
        public string sourcePrefab;
        public List<WeaponRecord> weapons = new List<WeaponRecord>();
        public List<MeshRecord> meshes = new List<MeshRecord>();
        public List<MaterialRecord> materials = new List<MaterialRecord>();
    }

    [MenuItem("Tools/TOKYONIX/Export StandKnife assets")]
    public static void Export()
    {
        string prefabPath = "Assets/Resources/PlayerController.prefab";
        GameObject prefab = AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath);
        if (prefab == null)
        {
            EditorUtility.DisplayDialog("TOKYONIX export failed",
                "Could not find " + prefabPath + ". Open the original StandKnife project.", "OK");
            return;
        }
        Component controller = prefab.GetComponent("PlayerController");
        if (controller == null)
        {
            EditorUtility.DisplayDialog("TOKYONIX export failed",
                "PlayerController component was not found on " + prefabPath + ".", "OK");
            return;
        }

        string root = EditorUtility.OpenFolderPanel("Choose export folder", Application.dataPath, "");
        if (string.IsNullOrEmpty(root)) return;
        string meshDir = Path.Combine(root, "meshes");
        string materialDir = Path.Combine(root, "materials");
        string textureDir = Path.Combine(root, "textures");
        Directory.CreateDirectory(meshDir);
        Directory.CreateDirectory(materialDir);
        Directory.CreateDirectory(textureDir);

        var manifest = new ExportManifest {
            unityVersion = Application.unityVersion,
            sourcePrefab = prefabPath
        };
        var exportedMeshes = new Dictionary<int, string>();
        var exportedMaterials = new HashSet<string>();

        SerializedObject serialized = new SerializedObject(controller);
        SerializedProperty weapons = serialized.FindProperty("_weapons");
        if (weapons == null || !weapons.isArray)
        {
            EditorUtility.DisplayDialog("TOKYONIX export failed",
                "PlayerController._weapons array could not be read.", "OK");
            return;
        }

        for (int wi = 0; wi < weapons.arraySize; wi++)
        {
            SerializedProperty weapon = weapons.GetArrayElementAtIndex(wi);
            var record = new WeaponRecord();
            record.name = weapon.FindPropertyRelative("Name")?.stringValue ?? ("Weapon_" + wi);

            SerializedProperty models = weapon.FindPropertyRelative("Models");
            if (models != null && models.isArray)
            {
                for (int ri = 0; ri < models.arraySize; ri++)
                {
                    Renderer renderer = models.GetArrayElementAtIndex(ri).objectReferenceValue as Renderer;
                    if (renderer == null || renderer.sharedMesh == null) continue;
                    Mesh mesh = renderer.sharedMesh;
                    string objPath;
                    if (!exportedMeshes.TryGetValue(mesh.GetInstanceID(), out objPath))
                    {
                        string meshGuid = AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(mesh));
                        if (string.IsNullOrEmpty(meshGuid)) meshGuid = Guid.NewGuid().ToString("N");
                        string file = Safe(mesh.name) + "_" + meshGuid.Substring(0, 8) + ".obj";
                        objPath = "meshes/" + file;
                        WriteObj(mesh, Path.Combine(root, objPath));
                        exportedMeshes[mesh.GetInstanceID()] = objPath;
                        manifest.meshes.Add(new MeshRecord {
                            name = mesh.name, obj = objPath, source = AssetDatabase.GetAssetPath(mesh),
                            vertices = mesh.vertexCount, subMeshes = mesh.subMeshCount
                        });
                    }

                    var rr = new RendererRecord {
                        objectName = renderer.name,
                        hierarchyPath = HierarchyPath(renderer.transform, prefab.transform),
                        mesh = objPath,
                        sourceMesh = AssetDatabase.GetAssetPath(mesh),
                        localPosition = V3(renderer.transform.localPosition),
                        localRotation = Q4(renderer.transform.localRotation),
                        localScale = V3(renderer.transform.localScale),
                        rootLocalMatrix = Matrix16(prefab.transform.worldToLocalMatrix * renderer.transform.localToWorldMatrix)
                    };
                    foreach (Material mat in renderer.sharedMaterials)
                    {
                        string materialPath = ExportMaterial(mat, root, materialDir, textureDir, exportedMaterials, manifest);
                        rr.defaultMaterials.Add(mat != null ? mat.name : "");
                    }
                    record.renderers.Add(rr);
                }
            }

            SerializedProperty skins = weapon.FindPropertyRelative("Skins");
            if (skins != null && skins.isArray)
            {
                for (int si = 0; si < skins.arraySize; si++)
                {
                    Material mat = skins.GetArrayElementAtIndex(si).objectReferenceValue as Material;
                    if (mat == null) continue;
                    ExportMaterial(mat, root, materialDir, textureDir, exportedMaterials, manifest);
                    record.skins.Add(new SkinRecord {
                        index = si, material = mat.name, source = AssetDatabase.GetAssetPath(mat)
                    });
                }
            }
            if (record.renderers.Count > 0) manifest.weapons.Add(record);
        }

        File.WriteAllText(Path.Combine(root, "manifest.json"),
            JsonUtility.ToJson(manifest, true), Encoding.UTF8);
        AssetDatabase.Refresh();
        int rendererCount = manifest.weapons.Sum(w => w.renderers.Count);
        EditorUtility.DisplayDialog("TOKYONIX export complete",
            "Exported " + manifest.weapons.Count + " weapon types, " + rendererCount +
            " weapon renderers, " + manifest.meshes.Count + " unique meshes and " +
            manifest.materials.Count + " materials.\n\nThe manifest now includes the original prefab's renderer-to-mesh and skin-slot mapping.",
            "OK");
    }

    private static string ExportMaterial(Material mat, string root, string materialDir,
        string textureDir, HashSet<string> exported, ExportManifest manifest)
    {
        if (mat == null) return "";
        string source = AssetDatabase.GetAssetPath(mat);
        string key = source + "|" + mat.name;
        if (!exported.Add(key)) return mat.name;
        var record = new MaterialRecord {
            name = mat.name, source = source,
            shader = mat.shader != null ? mat.shader.name : "",
            metallic = mat.HasProperty("_Metallic") ? mat.GetFloat("_Metallic") : 0f,
            smoothness = mat.HasProperty("_Glossiness") ? mat.GetFloat("_Glossiness") :
                (mat.HasProperty("_Smoothness") ? mat.GetFloat("_Smoothness") : 0f),
            baseColor = mat.HasProperty("_Color") ? "#" + ColorUtility.ToHtmlStringRGBA(mat.GetColor("_Color")) : "#FFFFFFFF",
            mainTexture = CopyTexture(mat, "_MainTex", textureDir, root),
            normalTexture = CopyTexture(mat, "_BumpMap", textureDir, root),
            metallicTexture = CopyTexture(mat, "_MetallicGlossMap", textureDir, root),
            occlusionTexture = CopyTexture(mat, "_OcclusionMap", textureDir, root),
            emissionTexture = CopyTexture(mat, "_EmissionMap", textureDir, root)
        };
        manifest.materials.Add(record);
        string filename = Safe(mat.name) + "_" + Mathf.Abs(key.GetHashCode()).ToString("x8") + ".json";
        File.WriteAllText(Path.Combine(materialDir, filename), JsonUtility.ToJson(record, true), Encoding.UTF8);
        return mat.name;
    }

    private static string CopyTexture(Material mat, string property, string textureDir, string root)
    {
        if (!mat.HasProperty(property)) return "";
        Texture2D tex = mat.GetTexture(property) as Texture2D;
        if (tex == null) return "";
        string source = AssetDatabase.GetAssetPath(tex);
        string ext = Path.GetExtension(source).ToLowerInvariant();
        if (ext != ".png" && ext != ".jpg" && ext != ".jpeg" && ext != ".tga") return "";
        string name = Safe(mat.name + "_" + property + "_" + tex.name) + ext;
        string destination = Path.Combine(textureDir, name);
        if (!File.Exists(destination))
        {
            string absolute = Path.GetFullPath(source);
            if (File.Exists(absolute)) File.Copy(absolute, destination, true);
            else
            {
                try {
                    RenderTexture rt = RenderTexture.GetTemporary(tex.width, tex.height, 0, RenderTextureFormat.ARGB32);
                    Graphics.Blit(tex, rt);
                    RenderTexture previous = RenderTexture.active;
                    RenderTexture.active = rt;
                    Texture2D readable = new Texture2D(tex.width, tex.height, TextureFormat.RGBA32, false);
                    readable.ReadPixels(new Rect(0, 0, tex.width, tex.height), 0, 0);
                    readable.Apply();
                    RenderTexture.active = previous;
                    RenderTexture.ReleaseTemporary(rt);
                    File.WriteAllBytes(destination, readable.EncodeToPNG());
                    UnityEngine.Object.DestroyImmediate(readable);
                } catch (Exception ex) {
                    Debug.LogWarning("Texture export skipped " + tex.name + ": " + ex.Message);
                    return "";
                }
            }
        }
        return "textures/" + name;
    }

    private static void WriteObj(Mesh mesh, string path)
    {
        var sb = new StringBuilder(mesh.vertexCount * 64);
        sb.AppendLine("# Exported by TOKYONIX StandKnifeAssetExporter");
        Vector3[] vertices = mesh.vertices;
        Vector3[] normals = mesh.normals;
        Vector2[] uv = mesh.uv;
        for (int i = 0; i < vertices.Length; i++)
            sb.AppendLine("v " + F(vertices[i].x) + " " + F(vertices[i].y) + " " + F(-vertices[i].z));
        for (int i = 0; i < uv.Length; i++)
            sb.AppendLine("vt " + F(uv[i].x) + " " + F(uv[i].y));
        for (int i = 0; i < normals.Length; i++)
            sb.AppendLine("vn " + F(normals[i].x) + " " + F(normals[i].y) + " " + F(-normals[i].z));
        for (int sub = 0; sub < mesh.subMeshCount; sub++)
        {
            int[] triangles = mesh.GetTriangles(sub);
            sb.AppendLine("g submesh_" + sub);
            for (int i = 0; i + 2 < triangles.Length; i += 3)
            {
                int a = triangles[i] + 1, b = triangles[i + 1] + 1, c = triangles[i + 2] + 1;
                sb.Append("f ");
                AppendVertex(sb, a, uv.Length, normals.Length);
                sb.Append(" ");
                AppendVertex(sb, c, uv.Length, normals.Length);
                sb.Append(" ");
                AppendVertex(sb, b, uv.Length, normals.Length);
                sb.AppendLine();
            }
        }
        File.WriteAllText(path, sb.ToString(), Encoding.UTF8);
    }
    private static void AppendVertex(StringBuilder sb, int index, int uvCount, int normalCount)
    {
        sb.Append(index);
        if (uvCount > 0 || normalCount > 0) {
            sb.Append("/");
            if (uvCount > 0) sb.Append(index);
            if (normalCount > 0) sb.Append("/" + index);
        }
    }
    private static string HierarchyPath(Transform t, Transform root)
    {
        var parts = new List<string>();
        while (t != null && t != root) { parts.Add(t.name); t = t.parent; }
        parts.Reverse();
        return string.Join("/", parts.ToArray());
    }
    private static float[] V3(Vector3 v) { return new[] { v.x, v.y, v.z }; }
    private static float[] Q4(Quaternion q) { return new[] { q.x, q.y, q.z, q.w }; }
    private static float[] Matrix16(Matrix4x4 m)
    {
        return new[] {
            m.m00, m.m01, m.m02, m.m03,
            m.m10, m.m11, m.m12, m.m13,
            m.m20, m.m21, m.m22, m.m23,
            m.m30, m.m31, m.m32, m.m33
        };
    }
    private static string F(float value) { return value.ToString("0.######", System.Globalization.CultureInfo.InvariantCulture); }
    private static string Safe(string value)
    {
        foreach (char c in Path.GetInvalidFileNameChars()) value = value.Replace(c, '_');
        return value.Replace("/", "_").Replace("\\", "_").Replace(" ", "_");
    }
}
#endif
