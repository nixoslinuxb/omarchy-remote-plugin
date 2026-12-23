import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import qs.Ui
import qs.Commons
import qs.Commons as Commons

// Phone remote: starts the service and shows the pairing QR.
BarWidget {
  id: root
  moduleName: "yhcramo.remote"

  readonly property string home: Quickshell.env("HOME") || ""
  readonly property string runtime: (Quickshell.env("XDG_RUNTIME_DIR") || "/run/user/1000") + "/omarchy-remote"
  readonly property string statePath: runtime + "/state.json"
  readonly property string presencePath: runtime + "/presence.json"
  // The service lives in the plugin directory, so a marketplace install is
  // self-contained. `omarchy plugin add` keeps the executable bit.
  readonly property string bin: Qt.resolvedUrl("omarchy-remote").toString().replace(/^file:\/\//, "")
  readonly property string mirrorBin: Qt.resolvedUrl("omarchy-mirror").toString().replace(/^file:\/\//, "")

  readonly property color foreground: bar ? bar.barForeground : Commons.Color.foreground
  readonly property color muted: Qt.darker(foreground, 1.5)
  readonly property color accent: bar ? bar.urgent : Commons.Color.urgent

  property var service: ({})
  property var presence: ({})
  property bool popupOpen: false
  property bool starting: false
  // The QR is only pairing information. Once a phone is talking to the service
  // the panel shows status instead, with this flag revealing the code again for
  // pairing another device or re-scanning on purpose.
  property bool showQr: false
  // True after this computer's clipboard was handed to the service, so the
  // paste icon can confirm it; reset whenever the panel is opened again.
  property bool clipboardSent: false
  // Arguments for the next omarchy-mirror run, mainly the chosen phone.
  property var mirrorArgs: []
  // Bumped only by the refresh button, so the QR image is re-read on demand.
  property int refreshTick: 0

  readonly property bool running: service.url !== undefined && service.url !== ""
  // Paired phones and whether each one is talking to the service right now.
  readonly property var devices: {
    var list = []
    var map = presence.devices || ({})
    for (var id in map) {
      // "local" is this computer's own bar client, not a phone.
      if (id === "local") continue
      list.push({ id: id, name: map[id].name || "Phone",
                  online: map[id].online === true,
                  battery: typeof map[id].battery === "number" ? map[id].battery : -1,
                  charging: map[id].charging === true })
    }
    list.sort(function (a, b) { return a.name.localeCompare(b.name) })
    return list
  }
  readonly property var onlineDevices: devices.filter(function (d) { return d.online })
  readonly property bool connected: running && onlineDevices.length > 0
  // Target for the paste icon. Kept even while the phone is away, so the choice
  // survives a short disconnect.
  property string clipboardDevice: ""

  function clipboardTarget() {
    if (clipboardDevice !== "" && devices.some(function (d) { return d.id === clipboardDevice }))
      return clipboardDevice
    if (devices.length === 1) return devices[0].id
    return ""
  }

  // Ask which phone when there is more than one; one phone is unambiguous.
  property bool clipboardPickerOpen: false
  function pickClipboardDevice(id) {
    clipboardDevice = String(id)
    clipboardPickerOpen = false
    deliverClipboard()
  }

  // The mirror belongs to exactly one phone for its whole lifetime, so the
  // target is chosen before it starts and never switched underneath a stream.
  property string mirrorDevice: ""
  property bool mirrorPickerOpen: false
  readonly property var mirrorState: presence.mirror || ({})
  // Phones waiting for this computer's user to allow the live view of the
  // playing window. Nothing is captured until allowed here.
  readonly property var liveRequests: (presence.live && presence.live.pending) || []
  function mirrorTarget() {
    if (mirrorDevice !== "" && onlineDevices.some(function (d) { return d.id === mirrorDevice }))
      return mirrorDevice
    // One online phone needs no question; several do, because guessing would
    // open the wrong screen and, worse, hand input to the wrong device.
    if (onlineDevices.length === 1) return onlineDevices[0].id
    return ""
  }
  function runMirror() {
    var target = mirrorTarget()
    mirrorArgs = target === "" ? [] : ["--device", target]
    mirrorProc.running = true
  }
  function pickMirrorDevice(id) {
    mirrorDevice = String(id)
    mirrorPickerOpen = false
    runMirror()
  }
  readonly property string qrPath: service.qr || ""
  // Hide the pairing code while a phone is actually attached.
  readonly property bool qrVisible: qrPath !== "" && (!connected || showQr) && !clipboardPickerOpen && !mirrorPickerOpen

  onConnectedChanged: if (!connected) showQr = false
  onPopupOpenChanged: {
    if (popupOpen) {
      clipboardSent = false
      clipboardPickerOpen = false
      mirrorPickerOpen = false
    } else {
      clipboardPickerOpen = false
      mirrorPickerOpen = false
    }
  }
  readonly property string mutePath: runtime + "/notifications-muted"
  property bool notificationsMuted: false
  readonly property string iconText: connected ? String.fromCodePoint(0xF0119) : String.fromCodePoint(0xF0989)

  function refresh() {
    if (!stateReader.running) stateReader.running = true
    if (!presenceReader.running) presenceReader.running = true
    if (!muteReader.running) muteReader.running = true
  }

  // Explicit refresh: re-read the files and make the QR image reload. The poll
  // timer already re-reads the files, so this only adds the visible part.
  function forceRefresh() {
    refreshTick++
    refresh()
  }

  function startService() {
    if (running || starting) return
    starting = true
    starter.running = true
  }

  function stopService() {
    stopper.running = true
  }

  function sendClipboard() {
    if (!running) {
      startService()
      return
    }
    if (devices.length === 0) return
    // Several phones: the icon opens a short list underneath instead of
    // guessing which one the user meant. The list comes up every time, not just
    // on the first paste: reusing a remembered target silently sent earlier
    // pastes to a phone the user was no longer looking at.
    if (devices.length > 1) {
      // The list lives in the popup, so it has to be on screen: a keybind or a
      // script can call paste with the panel closed.
      if (!popupOpen) open()
      mirrorPickerOpen = false
      clipboardPickerOpen = !clipboardPickerOpen
      return
    }
    deliverClipboard()
  }

  // The actual hand-off, once the target is settled. Kept apart from
  // sendClipboard() so picking a phone from the list sends straight away
  // instead of opening the list again.
  function deliverClipboard() {
    if (clipboardTarget() === "") return
    clipboardSent = false
    clipper.running = true
  }

  function toggleNotifications() {
    muteProc.running = true
  }

  // Ring a phone so it can be found. The CLI does the authenticated request,
  // so the bar never handles the service token.
  property string ringTarget: ""
  function ringPhone(id) {
    ringTarget = String(id)
    ringProc.running = true
  }

  function toggleMirror() {
    // A running session closes on click no matter which phone owns it.
    if (mirrorState.requested === true) {
      mirrorArgs = []
      mirrorProc.running = true
      return
    }
    if (onlineDevices.length > 1) {
      if (!popupOpen) open()
      clipboardPickerOpen = false
      mirrorPickerOpen = !mirrorPickerOpen
      return
    }
    mirrorPickerOpen = false
    runMirror()
  }

  function open() {
    popupOpen = true
    startService()
    refresh()
  }

  function close() {
    popupOpen = false
  }

  function toggle() {
    if (popupOpen) close()
    else open()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Component.onCompleted: refresh()

  ShellIpc {
    target: "yhcramo.remote"
    function open(): void { root.open() }
    function close(): void { root.close() }
    function toggle(): void { root.toggle() }
    function mirror(): void { root.toggleMirror() }
    function showQr(): void { root.showQr = true; root.open() }
    function hideQr(): void { root.showQr = false }
    function paste(): void { root.sendClipboard() }
    // Hand the clipboard to one phone by id/name, for a keybind or a script.
    function pasteTo(id: string): void { root.clipboardDevice = String(id); root.deliverClipboard() }
    function status(): string {
      return JSON.stringify({ running: root.running, connected: root.connected,
                              url: root.service.url || "", qr: root.qrPath,
                              clipboardSent: root.clipboardSent })
    }
  }

  // The service writes state.json, presence.json and the mute marker; it deletes
  // them when it stops. FileView does not report a *deletion*, so the widget read
  // stale data and the stop/refresh buttons looked dead. A tiny reader process is
  // used instead: it always reflects what is on disk right now.
  Process {
    id: stateReader
    command: ["bash", "-c",
      "pid=$(cat \"$1/pid\" 2>/dev/null) || exit 0\n" +
      "[ -n \"$pid\" ] && kill -0 \"$pid\" 2>/dev/null || exit 0\n" +
      "cat \"$2\" 2>/dev/null || true",
      "omarchy-remote-state", root.runtime, root.statePath]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var raw = String(text || "").trim()
        if (raw === "") { root.service = ({}); return }
        try { root.service = JSON.parse(raw) } catch (e) { root.service = ({}) }
      }
    }
  }

  Process {
    id: presenceReader
    command: ["bash", "-c",
      "f=\"$1\"; if [ -r \"$f\" ]; then cat \"$f\"; fi",
      "omarchy-remote-presence", root.presencePath]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var raw = String(text || "").trim()
        if (raw === "") { root.presence = ({}); return }
        try { root.presence = JSON.parse(raw) } catch (e) { root.presence = ({}) }
      }
    }
  }

  Process {
    id: muteReader
    command: ["bash", "-c", "test -e \"$1\"", "omarchy-remote-mute", root.mutePath]
    onExited: function (code, status) { root.notificationsMuted = (code === 0) }
  }

  // The file watcher stays as a fast hint; the readers do the real work.
  FileView {
    id: stateWatch
    path: root.statePath
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  FileView {
    id: presenceWatch
    path: root.presencePath
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  FileView {
    id: muteWatch
    path: root.mutePath
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  Process {
    id: starter
    command: [root.bin, "start"]
    onRunningChanged: if (!running) {
      root.starting = false
      settle.restart()
    }
  }

  Process {
    id: stopper
    command: [root.bin, "stop"]
    onRunningChanged: if (!running) settle.restart()
  }

  // Hands this computer's clipboard to the service, which the phone reads.
  Process {
    id: clipper
    command: ["bash", "-c",
      "dir=\"$1/clipboard-out\"\n" +
      "mkdir -p \"$dir\" || exit 1\n" +
      "tmp=\"$dir/.clip.$$\"\n" +
      "timeout 5 wl-paste --no-newline 2>/dev/null | head -c 1000000 > \"$tmp\" || { rm -f \"$tmp\"; exit 1; }\n" +
      "[ -s \"$tmp\" ] || { rm -f \"$tmp\"; exit 1; }\n" +
      "mv -f \"$tmp\" \"$dir/$2.txt\"",
      "omarchy-remote-clip", root.runtime, root.clipboardTarget()]
    // Only a real, non-empty clipboard counts as sent; an empty or failed
    // wl-paste exits non-zero so the icon does not lie.
    onExited: function (code, status) {
      if (code === 0) root.clipboardSent = true
      settle.restart()
    }
  }

  // Flips the notification-mute marker the service reads.
  Process {
    id: muteProc
    command: ["bash", "-c",
      "f=\"$1/notifications-muted\"; if [ -e \"$f\" ]; then rm -f \"$f\"; else mkdir -p \"$1\" && printf 1 > \"$f\"; fi",
      "omarchy-remote-notify", root.runtime]
    onRunningChanged: if (!running) settle.restart()
  }

  // Mirrors the phone into a window and drives it with this keyboard and mouse.
  Process {
    id: mirrorProc
    command: [root.mirrorBin].concat(root.mirrorArgs)
  }

  // Allow / deny a phone's request to show the playing window on this computer.
  property string liveDecisionTarget: ""
  property bool liveDecisionAllow: true
  function decideLive(id, allow) {
    liveDecisionTarget = String(id)
    liveDecisionAllow = allow
    liveDecisionProc.running = true
  }
  Process {
    id: liveDecisionProc
    command: [root.bin, root.liveDecisionAllow ? "live-allow" : "live-deny",
              "--device", root.liveDecisionTarget]
    onRunningChanged: if (!running) settle.restart()
  }

  // Rings one paired phone; the target is the row whose icon was clicked.
  Process {
    id: ringProc
    command: [root.bin, "ring", "--device", root.ringTarget]
  }

  // Opens the window that browses one phone's files and copies them here.
  property string filesTarget: ""
  function browseFiles(id) {
    filesTarget = String(id)
    filesProc.running = true
  }
  Process {
    id: filesProc
    command: [root.bin, "files", "--device", root.filesTarget]
  }

  Timer {
    id: settle
    interval: 700
    repeat: false
    onTriggered: root.refresh()
  }

  Timer {
    id: poll
    interval: 1500
    repeat: true
    running: true
    onTriggered: root.refresh()
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.iconText
    tooltipText: root.liveRequests.length > 0
      ? "Live view request — open to allow or deny"
      : (root.connected ? "Phone connected" : "Phone remote — waiting for the phone")
    active: root.connected
    onPressed: function(b) { if (b === Qt.LeftButton) root.toggle() }
  }

  PopupCard {
    id: popup
    anchorItem: button
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(340))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    Column {
      id: column
      width: parent.width
      spacing: Style.space(12)

      Row {
        width: parent.width
        spacing: Style.space(8)

        Text {
          textFormat: Text.PlainText
          text: root.iconText
          color: root.connected ? root.accent : root.foreground
          font.family: root.bar ? root.bar.fontFamily : Style.font.family
          font.pixelSize: Style.font.title
          anchors.verticalCenter: parent.verticalCenter
        }

        Column {
          width: parent.width - Style.space(30)
          spacing: Style.space(2)
          anchors.verticalCenter: parent.verticalCenter

          Text {
            textFormat: Text.PlainText
            text: "Phone remote"
            color: root.foreground
            font.family: root.bar ? root.bar.fontFamily : Style.font.family
            font.pixelSize: Style.font.subtitle
            font.bold: true
          }

          Text {
            textFormat: Text.PlainText
            text: !root.running ? "Service stopped"
              : root.devices.length === 0 ? "No phone paired"
              : root.onlineDevices.length === 0
                  ? root.devices.length + (root.devices.length === 1 ? " phone paired" : " phones paired")
                  : root.onlineDevices.length === 1
                      ? "Connected: " + root.onlineDevices[0].name
                      : root.onlineDevices.length + " phones connected"
            color: root.connected ? root.accent : root.muted
            font.family: root.bar ? root.bar.fontFamily : Style.font.family
            font.pixelSize: Style.font.caption
          }
        }
      }

      // A phone asked to show the playing window here: the user decides.
      Column {
        width: parent.width
        spacing: Style.space(6)
        visible: root.liveRequests.length > 0

        Text {
          textFormat: Text.PlainText
          text: "Show the playing video on this computer?"
          color: root.foreground
          font.family: root.bar ? root.bar.fontFamily : Style.font.family
          font.pixelSize: Style.font.bodySmall
        }

        Repeater {
          model: root.liveRequests

          Rectangle {
            required property var modelData
            width: parent.width
            height: liveRow.implicitHeight + Style.space(16)
            radius: Style.space(12)
            color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.07)
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.10)

            Row {
              id: liveRow
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.leftMargin: Style.space(10)
              anchors.rightMargin: Style.space(8)
              spacing: Style.space(8)

              Column {
                width: parent.width - Style.space(28) * 2 - Style.space(16)
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(2)

                Text {
                  textFormat: Text.PlainText
                  text: modelData.name
                  color: root.foreground
                  font.family: root.bar ? root.bar.fontFamily : Style.font.family
                  font.pixelSize: Style.font.caption
                  font.bold: true
                  elide: Text.ElideRight
                  width: parent.width
                }

                Text {
                  textFormat: Text.PlainText
                  text: modelData.title || "Playing video"
                  color: root.muted
                  font.family: root.bar ? root.bar.fontFamily : Style.font.family
                  font.pixelSize: Style.font.caption
                  elide: Text.ElideRight
                  width: parent.width
                }
              }

              GlassIconButton {
                boxSize: Style.space(28)
                glyphSize: Style.space(14)
                iconSource: Qt.resolvedUrl("icons/confirm.svg")
                tooltip: "Allow " + modelData.name + " to show the video"
                onClicked: root.decideLive(modelData.device, true)
              }

              GlassIconButton {
                boxSize: Style.space(28)
                glyphSize: Style.space(14)
                iconSource: Qt.resolvedUrl("icons/dismiss.svg")
                tooltip: "Deny " + modelData.name
                onClicked: root.decideLive(modelData.device, false)
              }
            }
          }
        }
      }

      // Who is paired, and who is online right now.
      Column {
        width: parent.width
        spacing: Style.space(4)
        visible: root.devices.length > 0

        Repeater {
          model: root.devices

          Row {
            required property var modelData
            width: parent.width
            spacing: Style.space(8)

            Rectangle {
              width: Style.space(7)
              height: Style.space(7)
              radius: width / 2
              anchors.verticalCenter: parent.verticalCenter
              color: modelData.online ? root.accent : root.muted
            }

            Text {
              textFormat: Text.PlainText
              // Battery is shown only while the phone is actually reporting:
              // an offline phone's last percentage would be misleading.
              text: modelData.name + (modelData.online && modelData.battery >= 0
                    ? " · " + modelData.battery + "%" + (modelData.charging ? " \uF0E7" : "")
                    : "")
              color: root.foreground
              font.family: root.bar ? root.bar.fontFamily : Style.font.family
              font.pixelSize: Style.font.caption
              elide: Text.ElideRight
              width: parent.width - Style.space(7) - Style.space(16)
                     - (modelData.online ? Style.space(28) * 2 + Style.space(16) : 0)
            }

            GlassIconButton {
              visible: modelData.online
              boxSize: Style.space(28)
              glyphSize: Style.space(14)
              iconSource: Qt.resolvedUrl("icons/files.svg")
              tooltip: "Browse files on " + modelData.name
              onClicked: root.browseFiles(modelData.id)
            }

            GlassIconButton {
              visible: modelData.online
              boxSize: Style.space(28)
              glyphSize: Style.space(14)
              iconSource: Qt.resolvedUrl("icons/ring.svg")
              tooltip: "Ring " + modelData.name
              onClicked: root.ringPhone(modelData.id)
            }
          }
        }
      }

      // Which phone the paste icon should use, shown where the icon is.
      Column {
        width: parent.width
        spacing: Style.space(6)
        visible: root.clipboardPickerOpen

        Text {
          textFormat: Text.PlainText
          text: "Send the clipboard to which phone?"
          color: root.foreground
          font.family: root.bar ? root.bar.fontFamily : Style.font.family
          font.pixelSize: Style.font.bodySmall
        }

        Repeater {
          model: root.devices

          Rectangle {
            required property var modelData
            width: parent.width
            height: Style.space(38)
            radius: Style.space(10)
            color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b,
                           pickerArea.containsMouse ? 0.14 : 0.07)
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.10)

            Text {
              anchors.left: parent.left
              anchors.leftMargin: Style.space(12)
              anchors.right: parent.right
              anchors.rightMargin: Style.space(12)
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              elide: Text.ElideRight
              // Which phone the previous paste went to, so the list still says
              // where the last hand-off landed even though it asks again.
              text: modelData.id === root.clipboardDevice
                  ? modelData.name + "  ·  last used"
                  : modelData.name
              color: root.foreground
              font.family: root.bar ? root.bar.fontFamily : Style.font.family
              font.pixelSize: Style.font.bodySmall
            }

            MouseArea {
              id: pickerArea
              anchors.fill: parent
              hoverEnabled: true
              // A sleeping phone still collects the file on its next poll, so the
              // choice is allowed; only a phone that never appeared is greyed.
              enabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.pickClipboardDevice(modelData.id)
            }

            Behavior on color {
              ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
            }
          }
        }
      }

      // Which phone the mirror icon should open, shown where the icon is.
      Column {
        width: parent.width
        spacing: Style.space(6)
        visible: root.mirrorPickerOpen

        Text {
          textFormat: Text.PlainText
          text: "Mirror which phone?"
          color: root.foreground
          font.family: root.bar ? root.bar.fontFamily : Style.font.family
          font.pixelSize: Style.font.bodySmall
        }

        Repeater {
          model: root.onlineDevices

          Rectangle {
            required property var modelData
            width: parent.width
            height: Style.space(38)
            radius: Style.space(10)
            color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b,
                           mirrorArea.containsMouse ? 0.14 : 0.07)
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.10)

            Text {
              anchors.left: parent.left
              anchors.leftMargin: Style.space(12)
              anchors.right: parent.right
              anchors.rightMargin: Style.space(12)
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              elide: Text.ElideRight
              text: modelData.name
              color: root.foreground
              font.family: root.bar ? root.bar.fontFamily : Style.font.family
              font.pixelSize: Style.font.bodySmall
            }

            MouseArea {
              id: mirrorArea
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.pickMirrorDevice(modelData.id)
            }

            Behavior on color {
              ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
            }
          }
        }
      }

      PanelSeparator { foreground: root.foreground }

      // QR — only while nothing is connected, or when the user asks for it.
      Item {
        width: parent.width
        visible: root.clipboardPickerOpen || root.mirrorPickerOpen ? false
                 : (root.connected && !root.showQr ? false : true)
        implicitHeight: visible ? Style.space(212) : 0

        Rectangle {
          anchors.fill: parent
          color: "#ffffff"
          radius: Style.space(8)
          visible: root.qrVisible
        }

        Image {
          id: qrImage
          anchors.centerIn: parent
          width: Style.space(196)
          height: Style.space(196)
          source: root.qrPath === "" ? "" : "file://" + root.qrPath + "?v=" + (root.service.started || 0) + "-" + root.refreshTick
          fillMode: Image.PreserveAspectFit
          smooth: false
          cache: false
          visible: root.qrVisible
        }

        Text {
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: root.running ? "Preparing QR…" : "Starting service…"
          color: root.muted
          font.family: root.bar ? root.bar.fontFamily : Style.font.family
          font.pixelSize: Style.font.bodySmall
          visible: !root.qrPath
        }
      }

      // Connected: no QR, just a quiet way to bring it back.
      Row {
        width: parent.width
        spacing: Style.space(8)
        visible: root.connected && !root.showQr

        Text {
          textFormat: Text.PlainText
          text: "A phone is connected. The QR code is only needed to pair a device."
          color: root.muted
          font.family: root.bar ? root.bar.fontFamily : Style.font.family
          font.pixelSize: Style.font.caption
          wrapMode: Text.WordWrap
          width: parent.width - Style.space(56)
        }

        GlassIconButton {
          iconSource: Qt.resolvedUrl("icons/qr.svg")
          tooltip: "Show the pairing QR code"
          onClicked: root.showQr = true
        }
      }

      Text {
        textFormat: Text.PlainText
        text: root.connected && !root.showQr
          ? "Both devices must be on the same Wi-Fi."
          : "Scan the QR with your phone camera. Both devices must be on the same Wi-Fi."
        color: root.muted
        font.family: root.bar ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
        width: parent.width
      }

      // While the code is shown on purpose, offer a way back to the compact view.
      Row {
        width: parent.width
        spacing: Style.space(8)
        visible: root.connected && root.showQr

        Text {
          textFormat: Text.PlainText
          text: "Hide the pairing code"
          color: root.muted
          font.family: root.bar ? root.bar.fontFamily : Style.font.family
          font.pixelSize: Style.font.caption
          anchors.verticalCenter: parent.verticalCenter
          width: parent.width - Style.space(56)
        }

        GlassIconButton {
          iconSource: Qt.resolvedUrl("icons/qr.svg")
          tooltip: "Hide the pairing QR code"
          active: true
          onClicked: root.showQr = false
        }
      }

      // Kept in the layout when the service stops, so the action row does not
      // jump up under the pointer between a stop and the next start.
      Text {
        textFormat: Text.PlainText
        text: root.running ? (root.service.url || "") : " "
        color: root.muted
        font.family: root.bar ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.caption
        elide: Text.ElideMiddle
        width: parent.width
        opacity: root.running ? 1 : 0
      }

      Text {
        textFormat: Text.PlainText
        text: {
          var fp = String(root.service.fingerprint || "")
          if (fp.length < 20) return " "
          return "Fingerprint: " + fp.substring(0, 11) + "…" + fp.slice(-8)
        }
        color: root.muted
        font.family: root.bar ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
        width: parent.width
        opacity: root.running ? 1 : 0
      }

      Item {
        id: actions
        width: parent.width
        implicitHeight: Style.space(48)

        Row {
          id: actionsRow
          anchors.centerIn: parent
          spacing: Style.space(10)
          layoutDirection: Qt.LeftToRight

          GlassIconButton {
            iconSource: Qt.resolvedUrl(root.running ? "icons/stop.svg" : "icons/play.svg")
            tooltip: root.running ? "Stop service" : "Start service"
            onClicked: root.running ? root.stopService() : root.startService()
          }

          GlassIconButton {
            iconSource: Qt.resolvedUrl("icons/refresh.svg")
            tooltip: "Refresh"
            onClicked: root.forceRefresh()
          }

          GlassIconButton {
            iconSource: Qt.resolvedUrl(root.clipboardSent ? "icons/clipboard-sent.svg" : "icons/clipboard.svg")
            tooltip: root.clipboardSent
              ? "Clipboard sent to the phone"
              : "Send this computer's clipboard to the phone"
            active: root.clipboardSent
            onClicked: root.sendClipboard()
          }

          GlassIconButton {
            iconSource: Qt.resolvedUrl("icons/mirror.svg")
            tooltip: "Mirror the phone and control it from here"
            onClicked: root.toggleMirror()
          }

          GlassIconButton {
            iconSource: Qt.resolvedUrl(root.notificationsMuted ? "icons/bell-off.svg" : "icons/bell.svg")
            tooltip: root.notificationsMuted ? "Phone notifications are off — click to enable"
                                      : "Phone notifications are on — click to silence"
            active: root.notificationsMuted
            onClicked: root.toggleNotifications()
          }
        }
      }
    }
  }

  // Phone messages, with the reply box inside the card. Lives beside the bar so
  // it can anchor to the top-right corner of the same screen.
  NotifyOverlay {
    id: overlay
    bar: root.bar
  }

  // Asks the desktop user to allow a phone's live view. Drawn on the overlay
  // layer so it stays visible over a fullscreen game or video, where the bar
  // panel is hidden.
  ConsentOverlay {
    id: consent
    bar: root.bar
  }

  // Presentation mode: black screen and/or laser dot following the pointer.
  PresentOverlay {
    id: present
    bar: root.bar
  }

  // A glass capsule holding one icon. No label: the icon is the whole control.
  component GlassIconButton: Item {
    id: glass
    property string iconSource: ""
    property string tooltip: ""
    property bool active: false
    property real boxSize: Style.space(48)
    property real glyphSize: Style.space(20)
    signal clicked()

    implicitWidth: boxSize
    implicitHeight: boxSize

    Rectangle {
      id: surface
      anchors.fill: parent
      radius: height * 0.22
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b,
                     glass.active ? 0.20 : (pointer.containsMouse ? 0.14 : 0.07))
      border.width: 1
      border.color: Qt.rgba(1, 1, 1, pointer.containsMouse ? 0.22 : 0.12)

      Behavior on color {
        ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
      }
      Behavior on border.color {
        ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
      }
    }

    // Specular highlight, the top half of the glass.
    Rectangle {
      anchors.fill: parent
      radius: height * 0.22
      gradient: Gradient {
        GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, 0.10) }
        GradientStop { position: 0.60; color: Qt.rgba(1, 1, 1, 0.00) }
      }
    }

    // Tint the white SVG to the bar foreground with a layer effect, the same
    // way Omarchy's own notification thumbnails do. A standalone MultiEffect
    // item is not supported by this Quickshell build.
    Image {
      id: glyph
      anchors.centerIn: parent
      width: glass.glyphSize
      height: glass.glyphSize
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
