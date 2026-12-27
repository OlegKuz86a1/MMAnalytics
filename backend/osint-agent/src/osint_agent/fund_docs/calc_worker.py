"""Isolated system-Python helper. Input is a read-only mount, no save or exports."""

import json
import subprocess
import sys
import time

import uno


def option(key, value):
    item = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
    item.Name = key
    item.Value = value
    return item


def evaluate(request):
    pipe = "pipe,name=mma_calc;urp;"
    proc = subprocess.Popen(
        [
            "/usr/lib/libreoffice/program/soffice",
            "--headless",
            "--nologo",
            "--norestore",
            "--nodefault",
            "--nofirststartwizard",
            "-env:UserInstallation=file:///tmp/profile",
            "--accept=" + pipe + "StarOffice.ComponentContext",
        ],
        stdout=subprocess.DEVNULL,
    )
    try:
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext(
            "com.sun.star.bridge.UnoUrlResolver", local
        )
        for _ in range(120):
            try:
                ctx = resolver.resolve("uno:" + pipe + "StarOffice.ComponentContext")
                break
            except Exception:
                if proc.poll() is not None:
                    raise
                time.sleep(0.1)
        else:
            raise TimeoutError
        desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
        doc = desktop.loadComponentFromURL(
            "file:///input.xlsx",
            "_blank",
            0,
            (
                option("Hidden", True),
                option("ReadOnly", True),
                option("Silent", True),
                option(
                    "MacroExecutionMode",
                    uno.getConstantByName("com.sun.star.document.MacroExecMode.NEVER_EXECUTE"),
                ),
                option(
                    "UpdateDocMode",
                    uno.getConstantByName("com.sun.star.document.UpdateDocMode.NO_UPDATE"),
                ),
            ),
        )
        if not doc or not doc.supportsService("com.sun.star.sheet.SpreadsheetDocument"):
            raise ValueError("load")
        try:
            doc.calculateAll()
            out = []
            for name, blocks in request:
                sheet = doc.Sheets.getByName(name)
                for x, y, u, v, points in blocks:
                    region = sheet.getCellRangeByPosition(x, y, u, v)
                    values = region.getDataArray()
                    formulas = region.getFormulaArray()
                    for row, col in points:
                        val = values[row - y][col - x]
                        f = formulas[row - y][col - x]
                        if not f.startswith("="):
                            val = "unsupported"
                        elif val is None:
                            val = "error"
                        elif not isinstance(val, (int, float)):
                            val = "text"
                        out.append(val)
            return out
        finally:
            doc.dispose()
    finally:
        proc.terminate()
        proc.wait(timeout=3)


if __name__ == "__main__":
    json.dump(evaluate(json.load(sys.stdin)), sys.stdout, allow_nan=False)
