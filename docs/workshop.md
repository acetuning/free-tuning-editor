# Your first map

The teaching project opens with three maps in an 8,192-byte synthetic image. Open it again with **File → Open teaching project**. You can experiment, save a copy, and return to the original lesson at any time.

## Read the surface

Select **Load response**. Each column represents one load breakpoint. Each row represents one speed breakpoint. The first cell is **90.0 a.u.** at speed **1000 rpm** and load **40**. Select a row to inspect its 2D curve, or drag the 3D surface to rotate it.

## Follow one edit all the way to the file

1. Double-click the first cell, enter **91**, and press Enter. The map stores unsigned 16-bit integers in little-endian order and multiplies them by **0.1** for display.
2. Choose **Maps → Show map in hexdump**. Set **8 bit** and **Hex**. At byte offset **0x82**, the original bytes `84 03` (900) have become `8E 03` (910).
3. Choose **Edit → Undo** and **Redo**. A rectangular table selection can also be copied, pasted, restored or changed by percentage from the right-click menu.
4. Save the project as a **.tbproj** to keep the original, version and definitions together. **Export edited binary** writes only the edited bytes.

![The teaching image in the Windows hexdump with its signal plot](images/hexdump-windows.png)

## Find and create the map yourself

For a visual exercise, open **examples/Gallery.bin**. Compare the peak at **0xBA**, the terraced surface at **0x2A0** and the two curves. All six cards come from the binary. Choose **Show in binary 2D** to see how each shape appears as a sequence of stored values.

![Four surfaces and two curves found in the synthetic Gallery.bin](images/potential-maps.png)

Automatic search uses the project's original image to locate structures. The gallery draws the current working values and updates after an edit or undo. In an OLS project, searchable embedded definitions also appear in the gallery with their recorded names. You can add them to the map library individually.

1. Export a clean copy of the teaching image and open the exported BIN. A raw image has no saved map names.
2. The **Potential maps** tab scans the BIN automatically. Filter for **11x14** and click the surface at **0x82**. Inspect the larger graph or its **Values**. Double-click to add it, or tick multiple cards and add them together. The score ranks structural evidence. Names, engineering units and the meaning of an axis require supporting information.
3. For manual creation choose **Hexdump**, set **16 bit**, **Little endian**, and use **Find → Go to file offset** to reach **82** (hex). Press **K**. Enter 11 rows, 14 columns, factor 0.1 and the unit a.u. Configure X with a file-backed axis at **0x66** and Y at **0x50**; both use unsigned 16-bit little-endian values.
4. A rectangular selection supplies the initial dimensions. A partial-width rectangle uses a row stride so the unselected columns keep their original bytes. Adjust the hexdump's column count to see where repeated rows begin.

Use **Find → Align rows at cursor** to place a suspected first cell in column zero. For 16-bit cells starting at an odd byte offset, navigate to the exact byte, align the rows there, then select 16 bit. **Reset row alignment** restores the original grid.

In **Binary · 2D**, drag from the first sample to the last to select a range. You can also click two endpoints when the first is outside a marked map. A single click inside a marked map opens its map window. Scroll with the wheel or touchpad to move along the file. Use **Ctrl +** and **Ctrl −** to zoom. On macOS, **Command +** and **Command −** also work. For the teaching surface, choose **u16** and **Little endian**, enter **82** and **1B4** as the first and last sample addresses and click **Set range**. Choose **11 × 14**, then **Create map** or **K**. The table covers bytes **0x82–0x1B5**, including both bytes of the last sample. From a gallery card, **Show in binary 2D** opens that exact area with its original geometry selected.

To find an unknown row length, enter **14** in **Columns** for the same selection. The dotted lines mark the beginning of each row. Decrease or increase the count with **W** and **M** or the arrow buttons next to **Columns** until the guides line up with repeating features. If the last row is incomplete, the endpoint button shows the exact address needed to complete or trim it. Click that button to adjust the selection, or choose another column count. **Auto** restores the suggested shapes and any matching map layout.

![Eleven successive rows of the 11 × 14 map in the binary waveform](images/binary-range.png)

## Transfer changes and definitions independently

Choose **Help → Open teaching files folder**. Open **Workshop.bin**, import **workshop.a2l** with base address zero, and add its three maps. The surface definition starts at ECU address 0x50, where the axes begin. The record layout places the actual first table cell at 0x82. Open **Changes → Import Modified binary** and select **Workshop-edited.bin** to preview one changed byte at 0x82. The folder also contains a JSON map pack and the airflow log used in the dyno example.

Use **Maps → Export map pack** for reusable definitions. Import definitions into the appropriate original and review the decoded preview. For an absolute-address description, enter the ECU address associated with the first file byte. A mismatched variant can have different map locations.

Use **Changes** to import a version or patch. In the preview, compare the original, current and incoming bytes. Select the ranges to apply and then export your edited binary. Inspect **Help → Supported file formats** for layout coverage.

The editing workflow draws on the published EVC guides to identifying maps in [text mode](https://www.evc.de/en/service/q1602.asp) and [2D mode](https://www.evc.de/en/service/q1603.asp).
