# Changelog

## [Unreleased]

- Shuffle through every eligible photo before repeating when a cell uses one album of up to 1,000 photos and no tags. Each frame keeps its place across restarts.

- Fix the library page, editor choices, dashboard photos and Lineups previews when importing the widget under a different ID.

- Show crops and other edits saved in Immich on dashboards and in Lineups, including at Full resolution.
- Fix Delete saving the library instead of removing it. Deletion asks for confirmation and leaves the photos in Immich untouched.

- Each frame gets its own photo. Two frames of the same size on one dashboard used to show the identical random photo, because a dashboard is rendered once per panel size and copied to every frame of that size. The widget now asks for a render per frame (`render.per_device_id`). In a mode that holds one photo for the day the extra render draws the same photo. (#4)
- Add an Orientation option. The default is Any. Auto matches the cell's shape on each frame when a dashboard is on both portrait and landscape frames (needs Tesserae newer than 0.514.0). Portrait, Landscape and Square show only that shape.
- Pick several albums and tags in one Albums and tags mode, matched Any or Every. Pickers drop the library name when only one is connected. Every only finds photos owned by the API key's user. Old Random from album and Random from tag cells open in the new mode on Tesserae 0.499.3 or later.
- Add a Full resolution option that reads the original photo first for large screens. An original this server can't draw (a RAW file, one past Pillow's pixel limit) or one over 64 MB is skipped and the preview is shown instead.
