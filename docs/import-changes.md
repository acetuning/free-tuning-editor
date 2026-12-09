# Importing changes

## Recognize unchanged maps from a reference project

With the destination image open, choose **Maps → Recognize maps from reference project** and select a saved `.tbproj` containing named definitions. The search compares the reference project's original firmware to the destination's original firmware. If the images are identical, it reuses the saved offsets.

For different images, the search checks every stored table cell in its original byte order and layout. It locates X and Y breakpoint arrays independently, including strided arrays. A table and its two axes can move by three different distances. Fixed axis values and index axes stay with the definition. Padding between rows or breakpoints can differ when the data itself identifies the component.

An independent match must occur once in each image. Where table or axis values repeat, the search can use an entire unchanged byte span connecting two components when that span occurs once in each image. A missing component, multiple candidates or conflicting context leaves the map out of the selection. The review lists the reason. Choose the verified definitions to add to your library. Importing these definitions writes no firmware bytes.

## Transfer edits between corresponding maps

Open or create the destination project, then use **Changes → Import changed maps from project**. Pick a saved `.tbproj` or a supported multi-version `.ols`.

1. For an OLS donor, choose the modified version. The reader compares it to its original firmware image. Encoded field and axis metadata determine storage and conversion. Select defaults for records without a specified storage type, and enter the ECU address that corresponds to offset zero. A zero base uses the project segment when available. Read the import notes for any skipped definitions.
2. The table shows donor maps containing changed data cells. Each map has its own destination. The initial proposal uses a unique name and shape, or matching original cell bytes in an existing map. If neither identifies a map, a unique occurrence of the whole original payload in the target can supply a file position. That temporary match uses the donor's storage layout and does not add a definition to the library.
3. Highlight a donor map to choose another destination. The selector lists targets with the same dimensions, including maps with different names and storage locations. Compare the units, axes and cell positions before selecting the pair. Transfer uses **row and column indices**, even when the axis breakpoints differ.
4. Choose the transfer method. The preview shows the first twenty changed cells of the highlighted map, including the current target value and the value after target encoding. Tick the maps to transfer. **Apply selected maps** commits the complete selection as one undoable edit.

| Method | Value written at each changed cell |
|---|---|
| Copy modified physical value | Modified donor value |
| Add physical difference | Current target value + modified donor value − original donor value |
| Apply percentage change | Current target value × modified donor value / original donor value |

A donor edit from 50 to 55 transferred onto a target cell currently at 80 gives **55**, **85** or **88**, respectively. The target's own scale, offset, byte order and numeric encoding determine the bytes written. Percentage changes with a zero original donor value are undefined and are counted as skipped. An overlap affecting the same destination bytes or an unrepresentable result is shown before applying. This transfer edits map data cells. Addresses, axis breakpoints, padding and source definitions remain part of their respective projects.

## Transfer byte differences

Opening a modified OLS version from **File → Open** keeps its project's true original as the comparison baseline. The selected version supplies the working image, so changed cells, binary export and change-patch export use the same pair. **Undo** once restores the original if this was the only change. **Redo** restores the selected version. If two versions have different lengths, choose another version or open the selected image on its own with its bytes as the baseline.

The other **Changes** menu items operate on file offsets. A modified BIN uses the open project's original as its reference. A donor BIN pair, a saved project and a selected OLS version each supply their own original and modified bytes. Equal-size donor images use a file offset shift of zero. For different sizes the matcher samples distinct byte windows and proposes one offset shift. Open the map-based import when maps have moved by different amounts.

The review shows the expected bytes, current bytes and incoming bytes. Only ready ranges can be selected. A conflict means the current bytes differ from both the expected and the incoming value. Already-applied bytes and ranges outside the target are reported separately. For a donor transfer the initial minimum is 70% ready, calculated over the donor's changed bytes. The preview lets you change this threshold and select individual ready ranges.

Intel HEX and Motorola S-record imports use explicitly addressed records. Enter the ECU address at file offset zero. Gaps between records do not change the current image. Opening an addressed file as a new image instead fills those gaps with `FF` and remembers the lowest address as the image base.

The Intel HEX reader accepts full-line semicolon comments before EOF and a standalone DOS end-of-file marker following the final record. It validates each record checksum and rejects any later data record.

An editor change patch (`.tbpatch`) includes expected and replacement bytes and the original image size. An IPS patch supplies replacement data at file offsets. IPS preview uses the project's original for its expected bytes. Fixed-size firmware editing supports IPS literal and run-length records; a request to change image size is reported during import. [IPS format reference](https://www.sneslab.net/wiki/IPS_file_format)
