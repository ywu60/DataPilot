"""Make artifacts/excel/retail_report_final.xlsx: the report plus two pages with pivot tables, a pivot chart and a slicer.

Usage: python -m analytics.finish_workbook [--input FOLDER] [--output FILE] [--replace | --clean]

This writes the definitions only. Excel fills them in when it opens the file, so open the file in Excel and save it there.
Until then the pivot tables are empty. Excel also stores the folder of the file, with your user name; --clean removes it
from a saved and closed file. The program never replaces an existing file unless it is told to, because that
file may have been saved, or changed, in Excel.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

from openpyxl.formatting.rule import FormulaRule

from analytics.build_workbook import BOLD, COUNT, GREEN, MONEY, NOTE, RED, build, page, put, read

ROOT = Path(__file__).resolve().parents[1]
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
DATA_FIELDS = 4294967294  # Excel's number for "the values" when there are several
HOME = "United Kingdom"
PERIODS = ("Dec 2009 - Nov 2010", "Dec 2010 - Nov 2011", "Dec 2011 (9 days)")


def cache(table: str, columns: list[str], items: dict[str, list[str]], number: int) -> str:
    """A pivot cache on an Excel table. Excel reads the rows itself when it opens the file."""
    fields = ""
    for column in columns:
        names = items.get(column)
        shared = f'<sharedItems count="{len(names)}">' + "".join(f"<s v={quoteattr(name)}/>" for name in names) + "</sharedItems>" if names else "<sharedItems/>"
        fields += f'<cacheField name="{column}" numFmtId="0">{shared}</cacheField>'
    return (f'{HEAD}<pivotCacheDefinition xmlns="{MAIN}" xmlns:r="{REL}" saveData="1" refreshOnLoad="1" createdVersion="6" refreshedVersion="6" '
            f'minRefreshableVersion="3" recordCount="0"><cacheSource type="worksheet"><worksheetSource name="{table}"/></cacheSource>'
            f'<cacheFields count="{len(columns)}">{fields}</cacheFields><extLst><ext uri="{{725AE2AE-9491-48be-B2B4-4EB974FC3084}}" xmlns:x14="{X14}">'
            f'<x14:pivotCacheDefinition pivotCacheId="{number}"/></ext></extLst></pivotCacheDefinition>')


def pivot(name: str, number: int, place: str, columns: list[str], items: dict[str, list[str]], row: str, column: str | None,
          values: list[tuple[str, str, int, bool]], corner: str, hide: str = "", top: int = 0, chart: bool = False) -> str:
    """A pivot table. ``values`` has (column, title, number format, as a share of the total)."""
    used = {title for title, *_ in values}
    fields = ""
    for field in columns:
        data = ' dataField="1"' if field in used else ""
        if field not in items:
            fields += f'<pivotField{data} showAll="0"/>'
            continue
        axis = ' axis="axisRow"' if field == row else ' axis="axisCol"' if field == column else ""
        entries = "".join(f'<item{" h=" + chr(34) + "1" + chr(34) if name_ == hide and field == row else ""} x="{i}"/>' for i, name_ in enumerate(items[field]))
        sort = ""
        if field == row:
            sort = (f'<autoSortScope><pivotArea dataOnly="0" outline="0" fieldPosition="0"><references count="1"><reference field="{DATA_FIELDS}" '
                    'count="1" selected="0"><x v="0"/></reference></references></pivotArea></autoSortScope>')
        fields += (f'<pivotField{axis} showAll="0"{" sortType=" + chr(34) + "descending" + chr(34) if sort else ""}{" measureFilter=" + chr(34) + "1" + chr(34) if top and field == row else ""}>'
                   f'<items count="{len(items[field]) + 1}">{entries}<item t="default"/></items>{sort}</pivotField>')
    across = columns.index(column) if column else -2
    data = "".join(f'<dataField name={quoteattr(title)} fld="{columns.index(field)}"{" showDataAs=" + chr(34) + "percentOfTotal" + chr(34) if share else ""} '
                   f'baseField="0" baseItem="0" numFmtId="{style}"/>' for field, title, style, share in values)
    limit = (f'<filters count="1"><filter fld="{columns.index(row)}" type="count" evalOrder="-1" id="1" iMeasureFld="0"><autoFilter ref="A1">'
             f'<filterColumn colId="0"><top10 val="{top}" filterVal="{top}"/></filterColumn></autoFilter></filter></filters>') if top else ""
    return (f'{HEAD}<pivotTableDefinition xmlns="{MAIN}" name="{name}" cacheId="{number}" applyNumberFormats="0" applyBorderFormats="0" applyFontFormats="0" '
            f'applyPatternFormats="0" applyAlignmentFormats="0" applyWidthHeightFormats="1" dataCaption="Values" updatedVersion="6" minRefreshableVersion="3" '
            f'createdVersion="6" indent="0" outline="1" outlineData="1" rowHeaderCaption={quoteattr(corner)}'
            f'{" colHeaderCaption=" + chr(34) + "Period" + chr(34) if column else ""}{" chartFormat=" + chr(34) + "1" + chr(34) if chart else ""}{"" if hide and top else " multipleFieldFilters=" + chr(34) + "0" + chr(34)}>'
            f'<location ref="{place}" firstHeaderRow="{1 if column else 0}" firstDataRow="{2 if column else 1}" firstDataCol="1"/>'
            f'<pivotFields count="{len(columns)}">{fields}</pivotFields><rowFields count="1"><field x="{columns.index(row)}"/></rowFields>'
            f'<colFields count="1"><field x="{across}"/></colFields><dataFields count="{len(values)}">{data}</dataFields>'
            f'<pivotTableStyleInfo name="PivotStyleLight16" showRowHeaders="1" showColHeaders="1" showRowStripes="0" showColStripes="0" showLastColumn="1"/>{limit}</pivotTableDefinition>')


def chart(sheet: str, name: str, first: int, rows: int) -> str:
    """A bar chart that belongs to a pivot table. Excel keeps its series in step with the table."""
    colors, series = ("9DB7D9", "1F5FA8", "D98E32"), ""
    for i, period in enumerate(PERIODS):
        letter = "IJK"[i]
        series += (f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/><c:tx><c:strRef><c:f>\'{sheet}\'!${letter}${first - 1}</c:f><c:strCache><c:ptCount val="1"/>'
                   f'<c:pt idx="0"><c:v>{period}</c:v></c:pt></c:strCache></c:strRef></c:tx><c:spPr><a:solidFill><a:srgbClr val="{colors[i]}"/></a:solidFill></c:spPr>'
                   f'<c:invertIfNegative val="0"/><c:cat><c:strRef><c:f>\'{sheet}\'!$H${first}:$H${first + rows - 1}</c:f></c:strRef></c:cat>'
                   f'<c:val><c:numRef><c:f>\'{sheet}\'!${letter}${first}:${letter}${first + rows - 1}</c:f></c:numRef></c:val></c:ser>')
    formats = "".join(f'<c:pivotFmt><c:idx val="{i}"/><c:spPr><a:solidFill><a:srgbClr val="{color}"/></a:solidFill></c:spPr></c:pivotFmt>' for i, color in enumerate(colors))
    title = "Net sales of the ten largest countries outside the United Kingdom, in pounds"
    return (f'{HEAD}<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{REL}">'
            f'<c:roundedCorners val="0"/><c:pivotSource><c:name>[retail_report_final.xlsx]{sheet}!{name}</c:name><c:fmtId val="0"/></c:pivotSource><c:chart>'
            f'<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:pPr><a:defRPr sz="1200" b="1"/></a:pPr><a:r><a:rPr lang="en-GB" sz="1200" b="1"/><a:t>{title}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>'
            f'<c:autoTitleDeleted val="0"/><c:pivotFmts>{formats}</c:pivotFmts><c:plotArea><c:layout/><c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/>{series}'
            '<c:gapWidth val="60"/><c:axId val="111"/><c:axId val="222"/></c:barChart>'
            '<c:catAx><c:axId val="111"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/><c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/><c:crossAx val="222"/><c:crosses val="autoZero"/></c:catAx>'
            '<c:valAx><c:axId val="222"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/><c:majorGridlines><c:spPr><a:ln w="6350"><a:solidFill><a:srgbClr val="DDDDDD"/></a:solidFill></a:ln></c:spPr></c:majorGridlines>'
            '<c:numFmt formatCode="#,##0" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:crossAx val="111"/><c:crosses val="autoZero"/></c:valAx></c:plotArea>'
            '<c:legend><c:legendPos val="b"/><c:overlay val="0"/></c:legend><c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart></c:chartSpace>')


def drawing() -> str:
    space = ('xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
             'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"')

    def anchor(a: tuple[int, int, int, int], body: str) -> str:
        return (f"<xdr:twoCellAnchor><xdr:from><xdr:col>{a[0]}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{a[1]}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>"
                f"<xdr:to><xdr:col>{a[2]}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{a[3]}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>{body}<xdr:clientData/></xdr:twoCellAnchor>")

    zero = '<a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
    graph = (f'<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="2" name="Sales chart" descr="Pivot chart: net sales of ten countries by period"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm>{zero}</xdr:xfrm>'
             f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:r="{REL}" r:id="rId1"/></a:graphicData></a:graphic></xdr:graphicFrame>')
    slicer = (f'<mc:AlternateContent><mc:Choice xmlns:a14="http://schemas.microsoft.com/office/drawing/2010/main" Requires="a14"><xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="3" name="complete_month"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm>{zero}</xdr:xfrm>'
              '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/drawing/2010/slicer"><sle:slicer xmlns:sle="http://schemas.microsoft.com/office/drawing/2010/slicer" name="complete_month"/></a:graphicData></a:graphic></xdr:graphicFrame></mc:Choice>'
              f'<mc:Fallback><xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="0" name=""/><xdr:cNvSpPr/></xdr:nvSpPr><xdr:spPr><a:xfrm>{zero}</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr><xdr:txBody><a:bodyPr/><a:p><a:r><a:rPr lang="en-GB"/><a:t>This is a slicer. It needs Excel 2010 or later.</a:t></a:r></a:p></xdr:txBody></xdr:sp></mc:Fallback></mc:AlternateContent>')
    return f"{HEAD}<xdr:wsDr {space}>{anchor((7, 23, 13, 45), graph)}{anchor((13, 6, 15, 13), slicer)}</xdr:wsDr>"


def relations(*targets: tuple[str, str]) -> str:
    return (f'{HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="{kind if kind.startswith("http") else REL + "/" + kind}" Target="{target}"/>' for i, (kind, target) in enumerate(targets, 1))
            + "</Relationships>")


def once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"{old!r} is there {text.count(old)} times")
    return text.replace(old, new)


def finish(folder: Path, output: Path) -> None:
    sales, groups = read(folder / "sales_daily.csv"), read(folder / "customer_groups.csv")
    countries, segments = sorted({row["country"] for row in sales}), sorted({row["segment"] for row in groups})
    book = build(folder)
    first = page(book, "Pivot sales", "Net sales by country and period",
                 "Two pivot tables and a pivot chart from “Data sales”. The buttons on the right filter all three. December 2011 has only nine days.",
                 [24, 20, 20, 18, 18, 3, 3, 24, 20, 20, 18, 18, 3, 12, 12])
    put(first, "A4", "Shown now", font=BOLD)
    put(first, "B4", '=IF(ROUND(B5-SUM(Sales[net_sales]),2)=0,"All days, 1 December 2009 to 9 December 2011","Filtered: only a part of the days or countries")')
    put(first, "A5", "Total of the left table", font=BOLD)
    put(first, "B5", '=GETPIVOTDATA("net_sales",$A$8)', "£#,##0.00")
    put(first, "D5", "Database", font=BOLD)
    put(first, "E5", "=Checks!C7", "£#,##0.00")
    put(first, "H7", f"The ten largest countries, without the {HOME}", font=BOLD)
    put(first, "A7", "All countries, largest first", font=BOLD)
    second = page(book, "Pivot customers", "Customer groups",
                  "A pivot table from “Data customers”. Only sales with a customer ID: 13% of gross sales have none and are missing here.", [26, 18, 18, 18, 18])
    put(second, "A4", "Customers", font=BOLD)
    put(second, "B4", '=GETPIVOTDATA("customers",$A$8)', COUNT)
    put(second, "C4", '=IF(B4=Checks!C17,"OK","CHECK")', font=BOLD)
    put(second, "A5", "Net sales", font=BOLD)
    put(second, "B5", '=GETPIVOTDATA("net_sales",$A$8)', MONEY)
    put(second, "C5", '=IF(ROUND(B5-SUM(CustomerGroups[net_sales]),2)=0,"OK","CHECK")', font=BOLD)
    put(second, "A6", "The groups come from the days since the last order, the number of orders and the net sales of each customer.", font=NOTE)
    for cell in ("C4", "C5"):
        second.conditional_formatting.add(cell, FormulaRule(formula=[f'LEFT({cell},2)="OK"'], fill=GREEN))
        second.conditional_formatting.add(cell, FormulaRule(formula=[f'{cell}="CHECK"'], fill=RED))
    for sheet in (first, second):  # before the data pages
        book.move_sheet(sheet, offset=-4)
    places = {sheet.title: number for number, sheet in enumerate(book.worksheets, start=1)}

    plain = io.BytesIO()
    book.save(plain)
    with zipfile.ZipFile(plain) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    text = lambda name: parts[name].decode("utf-8")
    sales_columns, group_columns = list(sales[0]), list(groups[0])
    sales_items = {"country": countries, "complete_month": ["No", "Yes"], "period": list(PERIODS)}
    group_items = {"segment": segments}
    net = [("net_sales", "Net sales", 3, False)]
    new = {
        "xl/pivotCache/pivotCacheDefinition1.xml": cache("Sales", sales_columns, sales_items, 101),
        "xl/pivotCache/pivotCacheDefinition2.xml": cache("CustomerGroups", group_columns, group_items, 102),
        "xl/pivotTables/pivotTable1.xml": pivot("SalesPivot", 101, f"A8:E{10 + len(countries)}", sales_columns, sales_items, "country", "period", net, "Country"),
        "xl/pivotTables/pivotTable2.xml": pivot("TopCountriesPivot", 101, "H8:L20", sales_columns, sales_items, "country", "period", net, "Country", HOME, 10, True),
        "xl/pivotTables/pivotTable3.xml": pivot("CustomerPivot", 102, f"A8:E{9 + len(segments)}", group_columns, group_items, "segment", None, [
            ("customers", "Customers", 3, False), ("customers", "Share of customers", 10, True),
            ("net_sales", "Net sales (£)", 3, False), ("net_sales", "Share of net sales", 10, True)], "Group"),
        "xl/charts/chart9.xml": chart("Pivot sales", "TopCountriesPivot", 10, 10),
        "xl/drawings/drawing9.xml": drawing(),
        "xl/slicerCaches/slicerCache1.xml": (
            f'{HEAD}<slicerCacheDefinition xmlns="{X14}" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" name="Slicer_complete_month" sourceName="complete_month">'
            f'<pivotTables><pivotTable tabId="{places["Pivot sales"]}" name="SalesPivot"/><pivotTable tabId="{places["Pivot sales"]}" name="TopCountriesPivot"/></pivotTables>'
            '<data><tabular pivotCacheId="101"><items count="2"><i x="0" s="1"/><i x="1" s="1"/></items></tabular></data></slicerCacheDefinition>'),
        "xl/slicers/slicer1.xml": f'{HEAD}<slicers xmlns="{X14}"><slicer name="complete_month" cache="Slicer_complete_month" caption="Complete month?" rowHeight="241300"/></slicers>',
        "xl/pivotTables/_rels/pivotTable1.xml.rels": relations(("pivotCacheDefinition", "../pivotCache/pivotCacheDefinition1.xml")),
        "xl/pivotTables/_rels/pivotTable2.xml.rels": relations(("pivotCacheDefinition", "../pivotCache/pivotCacheDefinition1.xml")),
        "xl/pivotTables/_rels/pivotTable3.xml.rels": relations(("pivotCacheDefinition", "../pivotCache/pivotCacheDefinition2.xml")),
        "xl/drawings/_rels/drawing9.xml.rels": relations(("chart", "../charts/chart9.xml")),
        f"xl/worksheets/_rels/sheet{places['Pivot sales']}.xml.rels": relations(
            ("pivotTable", "../pivotTables/pivotTable1.xml"), ("pivotTable", "../pivotTables/pivotTable2.xml"), ("drawing", "../drawings/drawing9.xml"),
            ("http://schemas.microsoft.com/office/2007/relationships/slicer", "../slicers/slicer1.xml")),
        f"xl/worksheets/_rels/sheet{places['Pivot customers']}.xml.rels": relations(("pivotTable", "../pivotTables/pivotTable3.xml")),
    }
    if set(new) & set(parts):
        raise ValueError("the report already has such parts")
    parts.update({name: content.encode("utf-8") for name, content in new.items()})

    place = f"xl/worksheets/sheet{places['Pivot sales']}.xml"
    parts[place] = once(text(place), "</worksheet>", (
        f'<drawing xmlns:r="{REL}" r:id="rId3"/><extLst><ext uri="{{A8765BA9-456A-4dab-B4F3-ACF838C121DE}}" xmlns:x14="{X14}"><x14:slicerList>'
        f'<x14:slicer xmlns:r="{REL}" r:id="rId4"/></x14:slicerList></ext></extLst></worksheet>')).encode()
    kinds = {"pivotCache/pivotCacheDefinition": "application/vnd.openxmlformats-officedocument.spreadsheetml.pivotCacheDefinition+xml",
             "pivotTables/pivotTable": "application/vnd.openxmlformats-officedocument.spreadsheetml.pivotTable+xml",
             "charts/chart9": "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
             "drawings/drawing9": "application/vnd.openxmlformats-officedocument.drawing+xml",
             "slicerCaches/": "application/vnd.ms-excel.slicerCache+xml", "slicers/": "application/vnd.ms-excel.slicer+xml"}
    types = "".join(f'<Override PartName="/{name}" ContentType="{kind}"/>' for name in new for start, kind in kinds.items() if name.startswith("xl/" + start))
    parts["[Content_Types].xml"] = once(text("[Content_Types].xml"), "</Types>", types + "</Types>").encode()
    links = "".join(f'<Relationship Id="{key}" Type="{kind}" Target="{target}"/>' for key, kind, target in (
        ("rIdP1", REL + "/pivotCacheDefinition", "pivotCache/pivotCacheDefinition1.xml"), ("rIdP2", REL + "/pivotCacheDefinition", "pivotCache/pivotCacheDefinition2.xml"),
        ("rIdS1", "http://schemas.microsoft.com/office/2007/relationships/slicerCache", "slicerCaches/slicerCache1.xml")))
    parts["xl/_rels/workbook.xml.rels"] = once(text("xl/_rels/workbook.xml.rels"), "</Relationships>", links + "</Relationships>").encode()
    main = once(text("xl/workbook.xml"), "<definedNames />", '<definedNames><definedName name="Slicer_complete_month">#N/A</definedName></definedNames>')
    main = once(main, "</workbook>", (
        '<pivotCaches><pivotCache cacheId="101" r:id="rIdP1"/><pivotCache cacheId="102" r:id="rIdP2"/></pivotCaches><extLst>'
        f'<ext uri="{{BBE1A952-AA13-448e-AADC-164F8A28A991}}" xmlns:x14="{X14}"><x14:slicerCaches><x14:slicerCache r:id="rIdS1"/></x14:slicerCaches></ext></extLst></workbook>'))
    parts["xl/workbook.xml"] = main.encode()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in parts.items():
            target.writestr(name, content)


def clean(path: Path) -> None:
    """Remove the folder and the user name that Excel stored in a saved workbook. Nothing else changes."""
    with zipfile.ZipFile(path) as source:
        parts = [(item, source.read(item)) for item in source.infolist()]
    temporary = path.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as target:
        for item, content in parts:
            if item.filename == "xl/workbook.xml":
                content = re.sub(rb"<mc:AlternateContent[^>]*><mc:Choice[^>]*><x15ac:absPath .*?</mc:AlternateContent>", b"", content)
            elif item.filename == "docProps/core.xml":
                content = re.sub(rb"(<cp:lastModifiedBy>)[^<]*", rb"\1DataPilot", content)
            elif item.filename.startswith("xl/pivotCache/pivotCacheDefinition"):
                content = re.sub(rb'(\srefreshedBy=")[^"]*', rb"\1DataPilot", content)
            target.writestr(item, content, zipfile.ZIP_DEFLATED)
    temporary.replace(path)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.finish_workbook", description=__doc__.split("\n")[0])
    parser.add_argument("--input", type=Path, default=ROOT / "artifacts/bi")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/excel/retail_report_final.xlsx")
    parser.add_argument("--replace", action="store_true", help="replace an existing file, and lose what was saved in it")
    parser.add_argument("--clean", action="store_true", help="remove the folder and the user name that Excel stored in the saved file")
    options = parser.parse_args(arguments)
    if options.clean:
        clean(options.output)
        print(f"Cleaned {options.output}")
        return 0
    if options.output.exists() and not options.replace:
        print(f"{options.output} exists already, so nothing was written. Use --replace to start again.", file=sys.stderr)
        return 1
    finish(options.input, options.output)
    print(f"Wrote {options.output}. Now open it in Excel and save it, so that the pivot tables are filled.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
