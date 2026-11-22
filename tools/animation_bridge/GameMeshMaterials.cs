using System.Text.Json;
using System.Text.Json.Nodes;
using CUE4Parse.UE4.Assets.Exports.Material;
using CUE4Parse.UE4.Assets.Exports.Texture;
using CUE4Parse_Conversion.Dto;
using CUE4Parse_Conversion.Options;
using CUE4Parse_Conversion.Textures;

// Preserve the SDK's mesh and skin verbatim; append embedded images to its GLB buffer.
internal static class GameMeshMaterials
{
    internal static byte[] Embed(byte[] glb, MeshMaterialDto[] slots)
    {
        var jsonLength = BitConverter.ToInt32(glb, 12);
        var doc = JsonNode.Parse(glb.AsSpan(20, jsonLength))!.AsObject();
        if (doc["materials"] is not JsonArray materials || materials.Count == 0) return glb;
        var lookup = new Dictionary<string, UUnrealMaterial>(StringComparer.OrdinalIgnoreCase);
        foreach (var slot in slots)
        {
            try
            {
                if (slot.Material?.Load() is not UUnrealMaterial mat) continue;
                lookup.TryAdd(mat.Name, mat);
                if (!string.IsNullOrWhiteSpace(slot.SlotName)) lookup.TryAdd(slot.SlotName, mat);
            }
            catch (Exception) { /* Materials can reference optional packages. Keep available slots. */ }
        }
        using var bin = new MemoryStream();
        var binStart = 20 + jsonLength + 8;
        bin.Write(glb, binStart, doc["buffers"]![0]!["byteLength"]!.GetValue<int>());
        var textures = new Dictionary<UTexture, int>();
        void Map(JsonObject target, string channel, UUnrealMaterial? resource)
        {
            if (resource is not UTexture tex) return;
            if (!textures.TryGetValue(tex, out int idx))
            {
                byte[]? png;
                try
                {
                    var image = TextureDecoder.Decode(tex, 2048, ETexturePlatform.DesktopMobile);
                    if (image == null) return;
                    png = TextureEncoder.Encode(image, ETextureFormat.Png, false, out _, 90);
                    if (png == null || png.Length < 8 || png[0] != 137) return;
                }
                catch (Exception) { return; } // Unsupported texture format; keep the material factors.
                while ((bin.Position & 3) != 0) bin.WriteByte(0);
                var views = doc["bufferViews"]!.AsArray();
                var view = views.Count;
                views.Add(new JsonObject { ["buffer"] = 0, ["byteOffset"] = (int) bin.Position, ["byteLength"] = png.Length });
                bin.Write(png);
                var images = (doc["images"] ??= new JsonArray()).AsArray();
                var list = (doc["textures"] ??= new JsonArray()).AsArray();
                idx = list.Count;
                list.Add(new JsonObject { ["source"] = images.Count });
                images.Add(new JsonObject { ["name"] = tex.Name, ["mimeType"] = "image/png", ["bufferView"] = view });
                textures.Add(tex, idx);
            }
            target[channel] = new JsonObject { ["index"] = idx };
        }

        foreach (var entry in materials.OfType<JsonObject>())
        {
            if (!lookup.TryGetValue(entry["name"]?.ToString() ?? "", out var unreal)) continue;
            var pars = new CMaterialParams();
            try { unreal.GetParams(pars); }
            catch (Exception) { continue; }
            var pbr = (entry["pbrMetallicRoughness"] ??= new JsonObject()).AsObject();
            pbr["metallicFactor"] = float.IsFinite(pars.MetallicValue) ? Math.Clamp(pars.MetallicValue, 0, 1) : 0f;
            if (pars.RoughnessValue > 0 && pars.RoughnessValue <= 1) pbr["roughnessFactor"] = pars.RoughnessValue;
            Map(pbr, "baseColorTexture", pars.Diffuse);
            if (pars.DiffuseColor is {} color)
                pbr["baseColorFactor"] = new JsonArray(Math.Clamp(color.R,0,1),Math.Clamp(color.G,0,1),Math.Clamp(color.B,0,1),1f);
            Map(entry, "normalTexture", pars.Normal);
            Map(entry, "emissiveTexture", pars.Emissive);
            if (entry["emissiveTexture"] != null) entry["emissiveFactor"] = new JsonArray(1f, 1f, 1f);
            if (pars.OpacityFromAlpha && pars.IsTransparent) entry["alphaMode"] = "BLEND";
        }
        doc["buffers"]![0]!["byteLength"] = (int) bin.Length;
        while ((bin.Position & 3) != 0) bin.WriteByte(0);
        var json = JsonSerializer.SerializeToUtf8Bytes(doc);
        var aligned = (json.Length + 3) & ~3;
        using var stream = new MemoryStream();
        using var writer = new BinaryWriter(stream);
        writer.Write(0x46546c67); writer.Write(2); writer.Write(28 + aligned + (int)bin.Length);
        writer.Write(aligned); writer.Write(0x4e4f534a); writer.Write(json);
        for (int i = json.Length; i < aligned; i++) writer.Write((byte)32);
        writer.Write((int)bin.Length); writer.Write(0x004e4942);
        bin.Position = 0; bin.CopyTo(stream);
        return stream.ToArray();
    }
}
