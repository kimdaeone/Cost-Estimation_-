using System.Runtime.InteropServices.JavaScript;
using System.Runtime.Versioning;
using System.Text;

[SupportedOSPlatform("browser")]
internal static partial class BrowserDrawing
{
    public static void Main() { }

    [JSExport]
    public static string Extract(byte[] bytes, string fileName)
    {
        using var input = new MemoryStream(bytes, writable: false);
        using var output = new MemoryStream();
        DrawingExtractor.WriteJson(input, fileName, output);
        return Encoding.UTF8.GetString(output.GetBuffer(), 0, (int)output.Length);
    }

    [JSExport]
    public static string MeasureBoundary(string json) => BoundaryArea.MeasureJson(json);
}
