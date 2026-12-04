using ACadSharp.IO;

if (args is ["--probe"])
{
    Console.WriteLine($"{typeof(DwgReader).Assembly.GetName().Name} {typeof(NetTopologySuite.Geometries.Geometry).Assembly.GetName().Name}");
    return;
}
if (args is ["boundary-area"])
{
    BoundaryArea.Run();
    return;
}
if (args.Length != 2) throw new ArgumentException("Usage: Extractor input.dwg output.json");
if (!Path.GetExtension(args[0]).Equals(".dwg", StringComparison.OrdinalIgnoreCase) || !Path.GetExtension(args[1]).Equals(".json", StringComparison.OrdinalIgnoreCase)) throw new ArgumentException("Expected input.dwg and output.json");
var output = Path.GetFullPath(args[1]);
Directory.CreateDirectory(Path.GetDirectoryName(output)!);
var temp = output + "." + Guid.NewGuid().ToString("N") + ".tmp";
try
{
    using (var input = File.OpenRead(args[0]))
    using (var stream = File.Create(temp))
        DrawingExtractor.WriteJson(input, Path.GetFileName(args[0]), stream);
    File.Move(temp, output, true);
}
finally { File.Delete(temp); }
