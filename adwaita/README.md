# qpwgraph (Adwaita)

GTK 4 and libadwaita frontend for the upstream qpwgraph graph drivers. The helper uses Qt offscreen. Each running window owns one helper over private pipes. PipeWire and ALSA MIDI port discovery, routing and patchbay matching use qpwgraph 1.0.5.

Build with qpwgraph's Linux dependencies, PyGObject, GTK 4 and libadwaita. Install just the additional frontend:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$HOME/.local"
cmake --build build --target qpwgraph-engine
cmake --install build --component adwaita
```

Drag between sockets or click two compatible sockets to toggle a route. Ctrl+L opens keyboard-accessible port selectors and the connection list. Drag a card to move it or drag the background to pan. Ctrl+scroll zooms, Ctrl+0 fits, and Ctrl+F searches. Ctrl+Z and Ctrl+Shift+Z undo and redo confirmed route changes.

Open a .qpwgraph file with Ctrl+O, inspect its rules in the connection list, then enable restoration when needed. Ctrl+Shift+S saves a snapshot of current connections. Exclusive mode is selectable in the connection list after opening a patchbay. Node positions are saved separately in the user's state directory.
