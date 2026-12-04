using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.IO;
using CSMath;
using System.Text;

Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
if (args.Length is < 1 or > 3 || File.Exists(args[0]))
    throw new ArgumentException("Supply a new output filename, optional extra line count and optional demolition quantity.");
int extraLines = args.Length >= 2 ? int.Parse(args[1]) : 0;
int demolitionQuantity = args.Length == 3 ? int.Parse(args[2]) : 7;
var drawing = new CadDocument();
var corners = new[] { new XYZ(0, 0, 0), new XYZ(900, 0, 0), new XYZ(900, 400, 0), new XYZ(0, 400, 0) };
for (int index = 0; index < corners.Length; index++)
    drawing.Entities.Add(new Line(corners[index], corners[(index + 1) % corners.Length]));
drawing.Entities.Add(new TextEntity { InsertPoint = new XYZ(60, 100, 0), Height = 12, Value = $"시험 철거({demolitionQuantity}개소)" });
for (int index = 0; index < extraLines; index++)
{
    int x = 1200 + index % 1000;
    int y = 600 + index / 1000 * 20;
    drawing.Entities.Add(new Line(new XYZ(x, y, 0), new XYZ(x + 10, y + 10, 0)));
}
DwgWriter.Write(args[0], drawing);
