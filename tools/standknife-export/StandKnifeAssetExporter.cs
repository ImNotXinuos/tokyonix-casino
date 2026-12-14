#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;

/// <summary>
/// Exports StandKnife mesh geometry and PBR texture/material data into a
/// browser-importable intermediate package. Run inside the original Unity
/// 2019.4 project: Tools > TOKYONIX > Export StandKnife assets.
/// </summary>
public static class StandKnifeAssetExporter
{
    [Serializable] private class MaterialRecord
    {
        public string name;
        public string shader;
        public float metallic;
        public float smoothness;
        public string baseColor;
        public string mainTexture;
        public string normalTexture;
        public string metallicTexture;
        public string occlusionTexture;
        public string emissionTexture;
    }

    [Serializable] private class MeshRecord
    {
        public string name;
        public string obj;
        public int vertices;
        public int subMeshes;
        public string source;
    }

    [Serializable] private class ExportManifest
    {
        public string sourceProject;
        public string unityVersion;
        public List<MeshRecord> meshes = new List<MeshRecord>();
        public List<MaterialRecord> materials = new List<MaterialRecord>();
    }

    [MenuItem("Tools/TOKYONIX/Export StandKnife assets")]
    public static void Export()
    {
        string root = EditorUtility.OpenFolderPanel("Choose export folder", Application.dataPath, "");
        if (string.IsNullOrEmpty(root)) return;

        string meshDir = Path.Combine(root, "meshes");
        string materialDir = Path.Combine(root, "materials");
        string textureDir = Path.Combine(root, "textures");
        Directory.CreateDirectory(meshDir);
        Directory.CreateDirectory(materialDir);
        Directory.CreateDirectory(textureDir);

        var manifest = new ExportManifest {
            sourceProject = "StandKnife",
            unityVersion = Application.unityVersion
        };

        string[] meshGuids = AssetDatabase.FindAssets("t:Mesh", new[] { "Assets" });
        foreach (string guid in meshGuids)
        {
            string path = AssetDatabase.GUIDToAssetPath(guid);
            Mesh mesh = AssetDatabase.LoadAssetAtPath<Mesh>(path);
            if (mesh == null || mesh.vertexCount == 0) continue;

            string file = Safe(mesh.name) + "_" + guid.Substring(0, 8) + ".obj";
            string full = Path.Combine(meshDir, file);
            try
            {
                WriteObj(mesh, full);
                manifest.meshes.Add(new MeshRecord {
                    name = mesh.name, obj = "meshes/" + file,
                    vertices = mesh.vertexCount, subMeshes = mesh.subMeshCount,
                    source = path
                });
            }
            catch (Exception ex) { Debug.LogWarning("TOKYONIX mesh export skipped " + path + ": " + ex.Message); }
        }

        string[] materialGuids = AssetDatabase.FindAssets("t:Material", new[] { "Assets" });
        foreach (string guid in materialGuids)
        {
            string path = AssetDatabase.GUIDToAssetPath(guid);
            Material mat = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (mat == null) continue;
            var record = new MaterialRecord {
                name = mat.name,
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
            File.WriteAllText(Path.Combine(materialDir, Safe(mat.name) + "_" + guid.Substring(0, 8) + ".json"),
                JsonUtility.ToJson(record, true), Encoding.UTF8);
        }

        File.WriteAllText(Path.Combine(root, "manifest.json"), JsonUtility.ToJson(manifest, true), Encoding.UTF8);
        AssetDatabase.Refresh();
        EditorUtility.DisplayDialog("TOKYONIX export complete",
            "Exported " + manifest.meshes.Count + " meshes and " + manifest.materials.Count +
            " materials.\n\nFolder: " + root +
            "\n\nThis package contains geometry and texture/material data. Renderer-to-material assignments must be resolved from the original weapon hierarchy before final in-game binding.",
            "OK");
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
                } catch (Exception ex) { Debug.LogWarning("Texture export skipped " + tex.name + ": " + ex.Message); return ""; }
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
        if (uvCount > 0 || normalCount > 0)
        {
            sb.Append("/");
            if (uvCount > 0) sb.Append(index);
            if (normalCount > 0) sb.Append("/" + index);
        }
    }

    private static string F(float value) { return value.ToString("0.######", System.Globalization.CultureInfo.InvariantCulture); }
    private static string Safe(string value)
    {
        foreach (char c in Path.GetInvalidFileNameChars()) value = value.Replace(c, '_');
        return value.Replace("/", "_").Replace("\\", "_").Replace(" ", "_");
    }
}
#endif
