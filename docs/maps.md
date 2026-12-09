# Working with maps

Open the workshop and choose **Load response**. This 11-row, 14-column surface starts at file offset `0x82`. The two bytes `84 03` there make the little-endian integer 900. With a factor of 0.1 and a physical offset of 0, the first cell displays 90. Set it to 91.5 and inspect the same address in the hex view. It holds `93 03`, or 915 raw. Undo restores both views.

## Create the workshop map yourself

1. Open the unlabelled workshop binary, or select the bytes of its map in the hex view. The table occupies `0x82` through `0x1B5`, inclusive. The two axes precede the table.
2. Place the cursor at `0x82` and press **K**. Give the map a name. Set 11 rows, 14 columns, `u16`, little endian, factor 0.1 and unit `a.u.`. Keep row-major storage and a zero stride for this packed table.
3. On **X axis**, select **From file**, enter `0x66`, type `u16`, little endian, factor 1. Set the name to Load and unit to a.u. On **Y axis**, enter `0x50` with the same encoding and name the axis Speed in rpm. The properties preview shows the first row as you change the definition.
4. Save the definition. The horizontal breakpoints start at 40 and increase by 25. The vertical breakpoints start at 1000 and increase by 320. Select a different row in the table to see that row in **2D Curve**. The table preview marks the selected cell. Drag the 3D surface to rotate and scroll with the wheel or touchpad to move it. **Ctrl +** and **Ctrl −** zoom it. On macOS you can also use **Command +** and **Command −**. Double-click to reset the view.
5. Save the project to retain definitions and edits together. Export a binary for its bytes, or export a map pack for its definitions.

A rectangular byte selection can supply the starting dimensions. Check the word width and byte order used by the hex grid before pressing K. For a curve, use one row or one column. A scalar uses one of each. Fixed breakpoints store values directly in a definition. Index axes label cells from zero. File-backed axes decode their own type, order and linear conversion independently of the table.


## Open and size a map on the binary plot

In **Binary · 2D**, click a marked map or its label to open a separate map window. The same gesture works in the **Signal** plot below **Hexdump**. Where maps overlap, choose the definition by name and dimensions. Drag to select a new region. A right-click on a map offers its address, properties, similar-map search and navigation through edited cells.

The map window shows the editable table and a live curve or surface. Use the arrows around **X · Columns** and **Y · Rows** to try dimensions at the same starting byte. **M** adds a column and **W** removes one. With focus on the plot or window background, left/right adjust columns and up/down adjust rows. **Add map** saves a candidate to the project. **Apply definition** updates a saved map. Both operations support Undo. Editing a cell changes the working image immediately.

The **Data Area** strip covers the entire file. Click or drag along it to center the active view. Calibration areas, map marks and edited bytes have separate rows. For supported OLS images the strip uses declared area bounds when available. In a raw binary its calibration areas are estimates. **Binary · 2D** starts with 2,048 samples across the plot. A wheel or touchpad scrolls through addresses, **Ctrl +** and **Ctrl −** zoom, and **View → Default view** restores the starting scale around the current position.

## Strides and addresses

Addresses in these properties are file offsets. A memory address from a calibration description requires the corresponding address mapping before it can identify a byte in a file. For a packed row-major map, cell (r, c) begins at `table_offset + (r × columns + c) × bytes_per_value`. With an explicit row stride, it begins at `table_offset + r × stride + c × bytes_per_value`. Column-major storage interchanges the role of row and column in this formula.

For example, consider rows containing a two-byte Y breakpoint followed by four two-byte values. Set Y's file offset to the start of the first breakpoint, its stride to 10 bytes, the table offset to two bytes later and the table row stride to 10 bytes. Editing a cell leaves the interleaved axis bytes intact.

## Find possible maps

Open a binary and inspect **Potential maps**. The local Rust engine examines the image for several storage layouts automatically. Candidates are grouped by shape. Each entry gives the table offset, breakpoint locations, cell encoding and structural evidence. Open a candidate to inspect its curve or surface, check the properties, then add the definition to the project. An anonymous table needs separate evidence for its name, physical units and conversion.

- **Word-counted axes** use one or two big-endian word counts followed by increasing word breakpoints. The detector proposes signed 16-bit cells and column-major order, a layout found in EDC16 calibrations. Curves require evidence from neighboring records.
- **Counted axes** use byte-sized column and row counts, or a single byte or little-endian word count for a curve. The scanner tries byte and word breakpoints and values, including signed encodings and optional alignment. Short records can be recovered when the same axis recurs exactly at the predicted end of the data. Two-point curves require three records. Two- and three-point curves also require differing payloads to distinguish repetitions of identical bytes.
- **Adjacent axes**, **shared axes** and **conventional shapes** search for increasing or decreasing 16-bit vectors and plausible grids. The generic detectors examine byte, word, double-word and float32 values in both byte orders. Their methods include reusing axes for neighboring tables. The workshop's 11 × 14 table appears at `0x82`.

When several complete counted records meet exactly at their boundaries, the search prioritizes their format. Strong independent pairs of adjacent axes can still contribute tables elsewhere in the image. Overlapping hypotheses are suppressed. A score ranks structural evidence. Signedness can remain ambiguous when two decodings give the same numbers. An inferred data-area range describes nearby 4 KiB blocks with calibration-like padding, smoothness and monotonic runs. The search also checks outside these areas.

**Maps → Find maps in address range** takes inclusive file offsets. Include all count words, axes and data. A short curve that needs confirmation from a neighbor also needs that neighbor inside the range. Python's `detect_maps(image, start, end)` uses an exclusive end. The explicit `generic` and `bosch` API modes restrict the search to the original generic or byte-counted methods, respectively.

### Navigate the signal and find similar maps

The **Signal** trace underneath **Hexdump** follows the visible rows. Its colored bands cover the detected map bytes. Hover over a band to read the name, dimensions and inclusive file addresses. Drag the divider above the trace to change its height.

Use **Find → Next potential map** or **Previous potential map** to jump through the candidates by address. From **Binary · 2D**, the same commands select the corresponding range. In the gallery, you can combine search terms such as `16x16 u16`, a detection method or an address, and set a minimum structural score.

Select a gallery card, project map or binary 2D range and choose **Find → Find similar maps**. The search compares every original raw cell in tables with the same dimensions and numeric type. It follows each table's own byte order, storage order and stride. Set the tolerance to zero for exact equality. A positive tolerance limits the largest individual cell difference as a percentage of the reference value range. For a constant reference it uses the magnitude of the constant, or one for an all-zero reference. You can restrict the search to project maps, detected maps or identical file-backed axis addresses. Open a result in binary 2D or add selected definitions to the project. [WinOLS manual, section 9.9](https://www.evc.de/ftp/winols/WinOLS%20HelpEn.pdf#page=208)

Use **Maps → Import definitions** to select several map CSVs at once. The addressing, dimensions and interpretation for each layout are described in the [map CSV guide](map-csv.md).

### Local comparison with reference definitions

The table counts exact matches on table offset, rows and columns. “Additional” counts proposals without that combination in the reference. Reference sets exclude scalars. Coverage depends on the binary layout and the completeness of its definitions. Private images and reference files are excluded from this repository.

| Image | Reference | Previous generic matches | Previous byte-counted matches | Automatic matches | Additional | Missed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ME7.5 A | 302 | 0 | 69 | 98 | 82 | 204 |
| ME7.5 B | 323 | 0 | 116 | 143 | 137 | 180 |
| ME7.5 C | 364 | 0 | 143 | 172 | 129 | 192 |
| ME7.5 D | 287 | 0 | 102 | 120 | 113 | 167 |
| EDC16CP33 | 3,256 | 30 | 0 | 1,220 | 39 | 2,036 |
| Other EDC16 project | 318 | 0 | 0 | 0 | 3 | 318 |

On ME7.5 C, 132 of the 172 matches also agreed on the data type, axis types and locations, and storage order. The EDC16CP33 matches comprised 681 surfaces and 539 curves. All 681 surfaces matched those additional storage properties. The curve axis locations could not be independently confirmed from the imported definitions. Native full-image scans on the measurement machine took about 0.06–0.17 seconds for the ME7.5 images, 0.23 seconds for EDC16CP33 and 1.4 seconds for the other EDC16 project, measured over three runs.

After building the native engine, run `python -m unittest discover -s tests -p test_detection.py` for word-counted maps, short curves, mixed layouts, truncated data and a random negative control. The separate `test_maps.py` suite also checks all 64 expected teaching tables in one image and searches by address range.

## Edit, interpolate and transfer

Double-click a table cell to enter a physical value. Integer cells quantize to the nearest representable raw step. Floating cells preserve their IEEE storage type. A selection can be copied to or pasted from a tab-separated rectangle. **Edit cells** opens arithmetic, range, interpolation and original-value operations. Paste and bulk edits apply as a single undo step. The 2D chart overlays the original curve when its data or axis changes. Large surfaces display a uniformly sampled grid. The table always edits the exact addressed cell.

Press **I** with a rectangle selected to interpolate. Left/right and top/bottom interpolate between two entered endpoints. Four corners performs bilinear interpolation over the selection. Five points blends that result towards a specified centre with a radial weight. Strength 100% uses the interpolated result, 50% moves the existing cells halfway towards it, and values above 100% extrapolate. The positions are row/column indices within the selection.

The map transfer command uses the selected source's changed cells. Absolute transfer copies their physical values. Delta transfer adds the source difference to each destination's current physical value. Percentage transfer multiplies by the source ratio. The preview counts cells outside each destination's dimensions and ratios that are undefined because the original source value was zero. Confirming applies the selected destination edits in one transaction.

The selection-to-map workflow and the interleaved-axis example follow concepts in the [WinOLS manual, sections 2.3–2.6](https://www.evc.de/ftp/Winols/WinOLS%20HelpEn.pdf#page=19).

## Extend a map

Select a project map or a card in **Potential maps**, then choose **Maps → Extend map edges**. Enter the number of rows or columns to add at each edge. The dialog previews the new address range, storage stride, breakpoints and corner values using the working binary. If a packed row grows wider, later rows start farther apart. Padded tables keep their explicit stride. You can override the first data byte and each file-backed axis address.

For axes stored together immediately before the table, **Recalculate immediately preceding axis addresses** fits the expanded axes before the new table start. For fixed labels, enter the new breakpoints and keep the original sequence between them. Press **OK** to save the definition. Undo restores its previous geometry. The operation reads the existing bytes and changes only project metadata. [WinOLS manual, map properties, page 150](https://www.evc.de/ftp/Winols/WinOLS%20HelpEn.pdf#page=150)

## Reuse a definition offline

Open **Maps → Local map database**, select the source map and choose **Save definition**. You can also save a selected potential map. Each entry keeps the original file name, its SHA-256 digest, the map properties and compressed byte ranges for the table and file-backed axes. Saving an entry again from the same original at the same address and dimensions updates it.

The top of the dialog shows the active SQLite file. **Database folder…** opens the database in the folder you choose or creates an empty one there. The application remembers this choice and refreshes the names in **Potential maps**. The previous database stays in its own folder and can be reopened there. The initial storage location is your account's application data directory.

Open a second project and search the database by name, unit, dimensions, offset or source file. **Use in this project** locates the table and axes in the original binary, then adds or updates the definition in one undo step. An identical original uses the saved offsets. Across different binaries, recognition checks all cell bytes and ignores inter-row padding. A unique matching table or axis can anchor another component at the same relative position. Independently relocated components need their own matching evidence. Missing or ambiguous matches show a reason.

The same checks supply saved names, scales and units when you run a structural search or create a map at the matching address and dimensions. This editor supports exact byte and geometry matching in its native SQLite format. WinOLS describes additional configurable conditions and a proprietary database format. [WinOLS manual, map database, pages 270–275](https://www.evc.de/ftp/Winols/WinOLS%20HelpEn.pdf#page=270)
