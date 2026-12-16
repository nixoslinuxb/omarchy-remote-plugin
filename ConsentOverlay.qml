import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Ui
import qs.Commons
import qs.Commons as Commons

// "Allow this phone to show the playing video here?" — an overlay-layer card.
//
// The bar panel is hidden while a game or video is fullscreen, which is
// exactly when a phone asks for the live view, so the request is drawn on the
// overlay layer instead: it stays visible above fullscreen windows. Nothing is
// captured until the computer's user clicks allow here (or runs
// `omarchy-remote live-allow`); deny refuses it.
PanelWindow {
  id: root

  property var bar: null
  readonly property string runtime: (Quickshell.env("XDG_RUNTIME_DIR") || "/run/user/1000") + "/omarchy-remote"
  readonly property string presencePath: runtime + "/presence.json"
  readonly property string bin: Qt.resolvedUrl("omarchy-remote").toString().replace(/^file:\/\//, "")

  readonly property color foreground: Commons.Color.popups.text
  readonly property color cardColor: Commons.Color.popups.background
  readonly property color muted: Qt.darker(foreground, 1.55)

  readonly property int cardWidth: Style.space(400)
  readonly property int gap: Style.space(12)
  readonly property int barTop: bar ? (bar.barSizeFor ? bar.barSizeFor(screen.name) : bar.barSize) : 0

  property var requests: []
  property string decisionTarget: ""
  property bool decisionAllow: true

  visible: requests.length > 0
  color: "transparent"
  screen: bar && bar.QsWindow && bar.QsWindow.window ? bar.QsWindow.window.screen : null
  exclusionMode: ExclusionMode.Ignore

  WlrLayershell.namespace: "omarchy-remote-live-consent"
  WlrLayershell.layer: WlrLayer.Overlay
  WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

  anchors {
    top: true
    right: true
    bottom: true
  }
  implicitWidth: cardWidth + gap * 2
  mask: Region { item: deck }

  function parsePresence(raw) {
    try {
      var data = JSON.parse(String(raw || "{}"))
      var pending = (data.live && data.live.pending) || []
      requests = Array.isArray(pending) ? pending : []
    } catch (error) {
      requests = []
    }
  }

  // presence.json is replaced atomically every couple of seconds; a small poll
  // always sees the newest file even when an inotify watch would miss a rename.
  Process {
    id: reader
    command: ["bash", "-c", "cat \"$1\" 2>/dev/null || true",
              "omarchy-remote-consent", root.presencePath]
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

  Process {
    id: decideProc
    command: [root.bin, root.decisionAllow ? "live-allow" : "live-deny",
              "--device", root.decisionTarget]
  }

  function decide(device, allow) {
    decisionTarget = String(device)
    decisionAllow = allow
    decideProc.running = true
  }

  Item {
    id: deck
    width: root.cardWidth
    anchors {
      top: parent.top
      right: parent.right
      topMargin: root.barTop + root.gap
      rightMargin: root.gap
    }
    implicitHeight: column.implicitHeight

    Column {
      id: column
      width: parent.width
      spacing: Style.space(8)

      Repeater {
        model: root.requests

        BorderSurface {
          id: card
          required property var modelData

          width: column.width
          height: body.implicitHeight + Style.space(20)
          radius: Style.cornerRadius
          color: root.cardColor
          borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(1)))

          Column {
            id: body
            anchors {
              left: parent.left
              right: parent.right
              top: parent.top
              margins: Style.space(12)
            }
            spacing: Style.space(8)

            Row {
              width: parent.width
              spacing: Style.space(8)

              Column {
                width: parent.width - buttons.width - Style.space(8)
                spacing: Style.space(2)

                Text {
                  textFormat: Text.PlainText
                  text: "Allow live view on this computer?"
                  color: root.foreground
                  font.family: Style.font.family
                  font.pixelSize: Style.font.body
                  font.bold: true
                  elide: Text.ElideRight
                  width: parent.width
                }

                Text {
                  textFormat: Text.PlainText
                  text: String(card.modelData.name || "Phone")
                      + (card.modelData.title ? "  ·  " + card.modelData.title : "")
                  color: root.muted
                  font.family: Style.font.family
                  font.pixelSize: Style.font.bodySmall
                  elide: Text.ElideRight
                  width: parent.width
                }
              }

              Row {
                id: buttons
                spacing: Style.space(6)
                anchors.verticalCenter: parent.verticalCenter

                GlassButton {
                  iconSource: Qt.resolvedUrl("icons/confirm.svg")
                  tooltip: "Allow " + String(card.modelData.name || "this phone")
                  onClicked: root.decide(card.modelData.device, true)
                }

                GlassButton {
                  iconSource: Qt.resolvedUrl("icons/dismiss.svg")
                  tooltip: "Deny " + String(card.modelData.name || "this phone")
                  onClicked: root.decide(card.modelData.device, false)
                }
              }
            }
          }
        }
      }
    }
  }

  // A small glass icon button, the same material as the bar panel's buttons.
  component GlassButton: Item {
    id: glass
    property string iconSource: ""
    property string tooltip: ""
    signal clicked()

    implicitWidth: Style.space(34)
    implicitHeight: Style.space(34)

    Rectangle {
      anchors.fill: parent
      radius: height * 0.28
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b,
                     pointer.containsMouse ? 0.22 : 0.12)
      border.width: 1
      border.color: Qt.rgba(1, 1, 1, pointer.containsMouse ? 0.32 : 0.18)

      Behavior on color {
        ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
      }
    }

    Image {
      id: glyph
      anchors.centerIn: parent
      width: Style.space(15)
      height: Style.space(15)
      source: glass.iconSource
      sourceSize.width: 64
      sourceSize.height: 64
      fillMode: Image.PreserveAspectFit
      smooth: true
      layer.enabled: glyph.status === Image.Ready
      layer.effect: MultiEffect {
        colorization: 1.0
        colorizationColor: root.foreground
      }
    }

    MouseArea {
      id: pointer
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: glass.clicked()
      onEntered: if (root.bar) root.bar.showTooltip(glass, glass.tooltip)
      onExited: if (root.bar) root.bar.hideTooltip(glass)
    }
  }
}
