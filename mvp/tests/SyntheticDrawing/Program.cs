using ACadSharp;
using ACadSharp.Entities;
using ACadSharp.IO;
using CSMath;
using System.Text;

Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
if (args.Length != 1 || File.Exists(args[0]))
    throw new ArgumentException("Supply a new output filename.");
var drawing = new CadDocument();
var corners = new[] { new XYZ(0, 0, 0), new XYZ(900, 0, 0), new XYZ(900, 400, 0), new XYZ(0, 400, 0) };
for (int index = 0; index < corners.Length; index++)
    drawing.Entities.Add(new Line(corners[index], corners[(index + 1) % corners.Length]));
drawing.Entities.Add(new TextEntity { InsertPoint = new XYZ(60, 100, 0), Height = 12, Value = "시험 철거(7개소)" });
DwgWriter.Write(args[0], drawing);
