import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons

// Presentation mode drawn by the shell: a black screen or a laser dot that
// follows the pointer, on the overlay layer so it covers every window without
// taking input (the layer-shell input region is empty). The phone toggles it
// through the service, which publishes the state in presence.json and the
// pointer position in present-pointer.json.
PanelWindow {
  id: root

  property var bar: null
  readonly property string runtime: (Quickshell.env("XDG_RUNTIME_DIR") || "/run/user/1000") + "/omarchy-remote"
  readonly property string presencePath: runtime + "/presence.json"
  readonly property string pointerPath: runtime + "/present-pointer.json"

  property bool active: false
  property bool black: false
  property bool laser: false
  property real dotX: -100
  property real dotY: -100
  property string pointerMonitor: ""
  readonly property string screenName: screen ? String(screen.name || "") : ""

  readonly property bool showing: active && (black || laser)

  visible: showing
  color: "transparent"
  screen: bar && bar.QsWindow && bar.QsWindow.window ? bar.QsWindow.window.screen : null
  exclusionMode: ExclusionMode.Ignore

  WlrLayershell.namespace: "omarchy-remote-present"
  WlrLayershell.layer: WlrLayer.Overlay
  WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

  anchors {
    top: true
    left: true
    right: true
    bottom: true
  }
  // Visual only: never swallow a click meant for the desktop below.
  mask: Region {}

  function parsePresence(raw) {
    try {
      var data = JSON.parse(String(raw || "{}"))
      var p = data.presentation || {}
      active = p.active === true
      black = p.black === true
      laser = p.laser === true
    } catch (error) {
      active = false
      black = false
      laser = false
    }
  }

  function parsePointer(raw) {
    try {
      var data = JSON.parse(String(raw || "{}"))
      dotX = Number(data.x || 0)
      dotY = Number(data.y || 0)
      pointerMonitor = String(data.monitor || "")
    } catch (error) { }
  }

  Process {
    id: reader
    command: ["bash", "-c", "cat \"$1\" 2>/dev/null || true",
              "omarchy-remote-present", root.presencePath]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.parsePresence(text)
    }
  }

  Timer {
    interval: 1000
    repeat: true
    running: true
    onTriggered: if (!reader.running) reader.running = true
  }

  FileView {
    id: pointerFile
    path: root.pointerPath
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: root.parsePointer(text())
  }

  // The pointer file is replaced atomically while the laser is on; reload it
  // often enough that the dot follows the mouse smoothly.
  Timer {
    interval: 34
    repeat: true
    running: root.showing && root.laser
    onTriggered: pointerFile.reload()
  }

  Rectangle {
    anchors.fill: parent
    color: "#000000"
    visible: root.black
  }

  Item {
    visible: root.laser && (root.pointerMonitor === "" || root.pointerMonitor === root.screenName)
    x: root.dotX - width / 2
    y: root.dotY - height / 2
    width: 26
    height: 26

    Rectangle {
      anchors.centerIn: parent
      width: 34
      height: 34
      radius: width / 2
      color: Commons.Color.urgent
      opacity: 0.22
    }
    Rectangle {
      anchors.centerIn: parent
      width: 16
      height: 16
      radius: width / 2
      color: "#ff3b30"
      border.width: 2
      border.color: "#ffd6d2"
    }
  }
}
