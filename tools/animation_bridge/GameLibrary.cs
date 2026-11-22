using System.Text.Json;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.UE4.AssetRegistry;
using CUE4Parse.UE4.Objects.Core.Misc;
using CUE4Parse.UE4.Versions;
using CUE4Parse.MappingsProvider.Usmap;
using CUE4Parse.UE4.Assets.Exports.StaticMesh;
using CUE4Parse.UE4.Assets.Exports.SkeletalMesh;
using CUE4Parse_Conversion.Dto;
using CUE4Parse_Conversion.Options;
using CUE4Parse_Conversion.Formats.Meshes;

internal static class GameLibrary
{
    internal static void Run(string command, string output)
    {
        using var request = JsonDocument.Parse(Console.In.ReadToEnd());
        var data = request.RootElement;
        string Get(string field) => data.TryGetProperty(field, out var v) ? v.GetString() ?? "" : "";
        if (!Enum.TryParse<EGame>(Get("engine"), out var version) || !Enum.IsDefined(version))
            throw new InvalidDataException("不支持所选的引擎版本");
        var baseDir = AppContext.BaseDirectory;
        CUE4Parse.Compression.OodleHelper.Initialize(Path.Combine(baseDir, "oodle-data-shared.dll"));
        CUE4Parse.Compression.ZlibHelper.Initialize(Path.Combine(baseDir, "zlib-ng2.dll"));
        using var provider = new DefaultFileProvider(Get("paks"), SearchOption.AllDirectories,
            new VersionContainer(version), StringComparer.OrdinalIgnoreCase);
        if (Get("mapping").Length > 0)
            provider.MappingsContainer = new FileUsmapTypeMappingsProvider(Get("mapping"), StringComparer.OrdinalIgnoreCase);
        provider.Initialize();
        provider.Mount();
        if (Get("key").Length > 0) provider.SubmitKey(new FGuid(), new FAesKey(Get("key")));
        if (provider.Files.Count == 0)
            throw new InvalidDataException("未能挂载资源。请检查资源目录、引擎版本及该游戏的 AESKey。");
        provider.PostMount();
        if (command == "game-index")
        {
            var models = new SortedDictionary<string,string>(StringComparer.OrdinalIgnoreCase);
            foreach (var file in provider.Files.Values.Where(f => f.Path.EndsWith("/AssetRegistry.bin", StringComparison.OrdinalIgnoreCase)))
            {
                using var archive = file.CreateReader();
                var registry = new FAssetRegistryState(archive);
                foreach (var entry in registry.PreallocatedAssetDataBuffers)
                {
                    var kind = entry.AssetClass.Text;
                    var path = entry.PackageName.Text;
                    if ((kind == "SkeletalMesh" || kind == "StaticMesh") && path.StartsWith("/Game/"))
                        models[path + "." + entry.AssetName.Text] = kind;
                }
            }
            if (models.Count == 0) throw new InvalidDataException("资源包中没有读到可用的模型注册表。");
            File.WriteAllText(output, JsonSerializer.Serialize(models));
            return;
        }
        var mesh = provider.LoadPackageObject(Get("asset"));
        var format = new GltfMeshFormat();
        var options = new ExportOptions();
        IReadOnlyList<CUE4Parse_Conversion.ExportFile> files;
        MeshMaterialDto[] materials;
        var paths = new Dictionary<string,string>();
        switch (mesh)
        {
            case UStaticMesh sm:
                using (var dto = new StaticMeshDto(sm, options.MeshQuality, options.NaniteMeshFormat, null))
                {
                    materials = dto.Materials.ToArray();
                    files = format.BuildStaticMesh(sm.Name, sm.Name, options, dto, paths);
                }
                break;
            case USkeletalMesh sk:
                using (var dto = new SkeletalMeshDto(sk, options.MeshQuality, options.NaniteMeshFormat, false))
                {
                    materials = dto.Materials.ToArray();
                    files = format.BuildSkeletalMesh(sk.Name, sk.Name, options, dto, paths);
                }
                break;
            default:
                throw new InvalidDataException("所选资源不是模型");
        }
        var glb = files.FirstOrDefault(f => f.Data.Length > 12 && BitConverter.ToUInt32(f.Data) == 0x46546c67);
        if (glb.Data == null) throw new InvalidDataException("资源缺少可显示的模型几何。");
        File.WriteAllBytes(output, GameMeshMaterials.Embed(glb.Data, materials));
    }
}
