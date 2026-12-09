# Map definitions and change scripts

A definition describes which bytes form a map. Its properties determine how to read those bytes, where each axis lives and how to convert a stored number to a physical value. Importing definitions leaves the image byte-for-byte intact. The binary, a map pack and a change script can describe three different things even when all belong to the same project.

## First import

1. Open the built-in workshop. Choose **Maps → Import definitions** and select `examples/workshop.a2l`.
2. Leave the image base at `0`. The preview contains a surface, a curve and a scalar. Add **Load_response** and open its table. The first cell is **90.0 a.u.**, with load **40** and speed **1000 rpm**. The first cell's two bytes at file offset `0x82` represent **900**, and its conversion factor is **0.1**.
3. Export your definitions as a JSON map pack. The pack travels separately from the image. Share it with the matching original or with instructions identifying the matching software revision.

For an ECU-addressed file, enter the CPU address corresponding to byte zero of the binary. For example, a record at `0x800120` in a contiguous image beginning at `0x800000` maps to file offset `0x120`. This calculation assumes a contiguous address range. A read containing concatenated banks with gaps needs the corresponding individual segment or rebased definitions. The import review identifies records outside the selected image.

## Definition formats

| File | What the editor imports | Addressing and limits |
| --- | --- | --- |
| Native JSON map pack | Names, notes, byte offsets, types, endian order, dimensions, row stride, storage order, affine conversions and both axes | Uses file offsets. Explicit breakpoints and file-backed axes survive a save and reload. The file identifies itself with `"format": "tunersbay.map-pack"` and version `1`. |
| WinOLS CSV or JSON map list | Numeric records with `DataOrg`, `Rows`, `Columns`, `Fieldvalues.StartAddr`, signedness, units and scale. Supports explicit numeric axis values, EEPROM axes and line padding | Project-relative `StartAddr` has priority. The importer subtracts the chosen image base only for a `.Cpu` address. Decimal, `$hex` and `0xhex` addresses are accepted. Linear and reciprocal scales support a raw pre-offset. Difference displays, interleaved cells, reverse and additive axes produce diagnostics. Export with English property names. |
| WinOLS KP map pack | Native xdfkit decoder for compatible inline 1xx and ZIP-based 2xx/3xx, 5xx and 8xx layouts. Reads actual dimensions, storage order, signed and floating types, both endian orders, units, linear and reciprocal scales, static breakpoints and EEPROM axis addresses. | Full records use project-relative file offsets. Cumulative and reversed-storage axes become explicit breakpoints sampled from the open image. The editor keeps cells and axes together in storage order. Difference and percent layouts are reported when the required comparison data is unavailable. Some variants within the same header family require the older geometry recovery reader. Its warning identifies raw values and caller-selected types. Check recovered map positions and dimensions before editing. [KP layout reference](https://github.com/nyetlabs/xdfkit/blob/v0.1.7/docs/kp-format.md) |
| WinOLS OLS project | Named records in supported project layouts, including relative/absolute addresses, numeric encoding, conversion, column-major map geometry and available ROM-backed axes | When the base is zero and a segment base is available in the project, the importer shows the inferred base. Entries with unspecified type encoding use the selected fallback numeric category and byte order. Old projects can contain extractable firmware but no decodable named records. |
| ASAP2 / A2L | `VALUE`, `VAL_BLK`, `CURVE` and `MAP`, resolved per module. Supports direct row/column storage, signed/unsigned integer and IEEE 32/64-bit cells, inline standard axes, shared axes and fixed numeric axes. Resolves layout position, alignment and counts from the image. Supports identity, linear and invertible linear-subset rational conversions | The included Rust parser reads the ASAP2 grammar and local include files. CPU addresses use the chosen base. Unsupported layouts, such as indirect pointer storage, bit fields, mixed-endian expressions, interleaved values and non-linear conversions, are reported by record. Certain historic vendor dialects produce a parser error. [ASAM format overview](https://www.asam.net/standards/detail/mcd-2-mc/) · [ASAP2 parser](https://docs.rs/a2lfile/) |
| DAMOS text (`.dam`, `.damos`) | ASAP2-formatted text or DAMPAR_03. For DAMPAR, scalar `SPZ 1 / ABL 0` and the supported EDC15C and ME7 directly stored curve/map layouts. Resolves signed width, axis source names, supported linear `REG/REP` conversions, stored axis counts and the calibration record's address | DAMPAR records use the selected byte order. Optional project base `PBA` is applied before subtracting the image base. The maximum row or column count comes from the relevant `FKX/FKY` record. Diagnostic variables, tabulated/nonlinear conversions and other legacy record layouts are outside this reader. |
| TunerPro XML XDF | Numeric `XDFCONSTANT` and `XDFTABLE` records. Handles relative base offsets, embedded data, signed and floating types, both byte orders, per-row strides, numeric labels and affine equations in `X` | XDF uses the file's own `BASEOFFSET` and `subtract` flag. Linked expressions, reversed binary strides, bitfields, per-cell equations and other non-affine formulas are reported. [TunerPro table reference](https://tunerpro.net/WebHelp/source/xdftableeditor.htm) |

WinOLS map lists can omit properties at export time. Include the dimensions, data organization, addressing and scaling properties for both field and axes when creating a list for transfer. A map-list export contains metadata. To move edited data, use the change import commands. [EVC reference, project export](https://www.evc.de/ftp/Winols/WinOLS%20HelpEn.pdf#page=104)

The synthetic `examples/workshop.kp` contains the same three maps, conversions and axis breakpoints as the workshop A2L. Import either definition set into the built-in workshop to compare the values.

## WinOLS text change scripts

Choose **Changes → Import WinOLS text change script** or drop a `.winolsskript` file onto the open editor. The importer evaluates its data operations against a temporary copy of the project's original. The preview compares the result with your current edits. Select the ready ranges and apply. One undo restores every selected range in that import.

Try `examples/workshop.winolsskript` in the built-in workshop. The script locates the raw little-endian word **500** at file offset `0x340` and changes it to **525**. The reference gain displays **5.25** after applying and **5.00** after undo.

| Syntax | Behavior |
| --- | --- |
| `requires_winols "version"`, `requires_hexdump` | Recognizes the script version declaration and whole-image context. Supported commands are interpreted locally. |
| `begin_requires … end_requires`, `begin_executable … end_executable` | Checks applicability first, then evaluates the executable section in order. Each section defines its own search groups. |
| `search G encoding address deviation 0% "values"` | Finds exact sequences within the inclusive byte deviation on either side of the nominal address. Further searches in group G intersect relative byte offsets. `?` and `??` match one whole cell. |
| `unique G` | Requires exactly one known group occurrence. |
| `replace_mode absolute percent difference2` | Offers the declared choices and initially selects the first. A lone `all` enables all declared replace instructions in file order. |
| `replace G encoding address best\|all absolute\|difference2\|percent "values"` | Adds each retained group displacement to the replacement address. Absolute writes the supplied value. Difference2 adds a signed delta. Percent changes the current unsigned cell by the given percentage. A wildcard preserves the cell. |
| `eByte`, `eLoHi`, `eHiLo`, `eLoHiLoHi`, `eHiLoHiLo` | Unsigned byte, 16-bit little/big endian and 32-bit little/big endian. The `eDWord` alias selects 32-bit little endian. Addresses and integers support decimal and explicit `0x` notation. |

For a nonzero search tolerance, an exact hit at the nominal address proves that the best displacement is zero. The importer can apply that case. Approximate-only matches, ambiguous equally near best hits, unproven `all` or `unique` results, fractional percent rounding and cell overflow produce a line-numbered error. Map insertion, map-scoped scripts, encrypted scripts, Lua and unrecognized instructions also produce a diagnostic. The editor prepares the complete change set before offering any write. [EVC scripting reference, §14.1](https://www.evc.de/ftp/Winols/WinOLS%20HelpEn.pdf#page=304)


## Calibrate a map or axis

Open **Map properties**, select **Map**, **X axis** or **Y axis**, and click **ƒ(x) Calculate…**. Enter a formula or use two reference pairs for a line. To fit a shifted reciprocal curve, enter three distinct pairs. **Points from image** reads the raw values at the displayed positions using the map’s storage order and the axis’s actual byte stride. Use **Reference pairs** to enter measurements from other positions. [WinOLS manual, §5.25.1](https://www.evc.de/ftp/winols/WinOLS%20HelpEn.pdf#page=147)

In the workshop’s Load response map, open the X axis and choose **Points from image**. Set the first raw breakpoint (40) to 100 and the last (365) to 750. The resulting factor is 2 and the offset is 20. Typing 230 into the displayed-value test returns a raw value of 105. Confirm the calculator and the properties dialog to update the chart. Undo restores the previous labels and scaling.

The **Expression** field accepts numbers, parentheses, arithmetic operators and parameters P1 through P4. Mark the input/output checkbox if your source formula calculates the raw value from the displayed value. For example, `48 / (2*x + 6) + 5` gives 11 at raw 1, 9 at raw 3 and 8 at raw 5. Raw −3 is undefined, and displayed 5 has no finite inverse. An edit that would store a pole is rejected. Fixed breakpoint lists contain physical values. The calculator converts each listed number when you accept a calibration on a fixed axis.
