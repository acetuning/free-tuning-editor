# Import maps from CSV

Open the firmware image and choose **Maps → Import definitions…**. Select the CSV files for that image. Review the map names, dimensions and file offsets in the picker before adding them to the project. Importing definitions leaves the image bytes unchanged.

| Export | Contents | Address and shape |
| --- | --- | --- |
| WinOLS property list | Map and axis encodings, factor, offset, units and optional row padding. | `Fieldvalues.StartAddr` is a file offset. For `Fieldvalues.StartAddr.Cpu`, the importer subtracts the image base. |
| WinOLS compact list | Address, size and optional name, ID and comment. | `Size` is **columns × rows**. Decimal, `$hex` and `0xhex` addresses refer to the start of the project. |
| ECM Titanium exported map | One map per file, with driver, hexadecimal table offset, axis labels, numeric breakpoints, unit and physical cell values. | `Size` is **rows × columns**. `Addr` is the table's offset in the original binary. |

For a compact WinOLS list, choose the raw cell type and byte order used by your firmware. The importer starts with row-major storage and index axes. You can refine these in map properties. It recognizes the English and German list headers, quoted names, UTF-8, UTF-16 with BOM and older Windows-1252 files. The WinOLS documentation describes the selectable export columns and project-relative decimal addresses. [WinOLS manual, section 4.12.6](https://www.evc.de/ftp/Winols/WinOLS%20HelpEn.pdf#page=104)

For ECM, select files with names ending in `__map1of2`, `__map2of2` and similar together. Each part keeps its own address. Breakpoints come from the CSV as fixed physical values. The importer tests byte and word interpretations of the original binary at the declared offset. It checks row- and column-major order and compares every cell using a linear conversion. An inferred conversion must reproduce all exported values within 0.05 of the exported unit. The map description records the maximum residual. Signedness can remain ambiguous when a table occupies the positive half of the raw range.

When the matrix has fewer than three distinct physical values, or none of the tested encodings fits the image, the picker reports that the encoding is unverified. The map retains its address, shape and fixed axes, and displays raw cells with the selected type and byte order. The description retains the exported unit. Invalid dimensions and out-of-image maps produce a diagnostic. Dyno log CSVs use the separate dyno importer.

Three private ECM export folders provided 484 matrices paired with original firmware. All 484 recovered their exported addresses, dimensions and axes. For 321 matrices the inferred conversions reproduced every physical cell within 0.007 of its exported value. The other 163 had fewer than three distinct values. In a separate compact WinOLS export, 23 entries also had matching KP definitions. All 23 agreed on name, table offset, rows and columns. These files are excluded from the project.
