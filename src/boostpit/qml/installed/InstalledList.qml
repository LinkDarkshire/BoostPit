pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import BoostPit.Bridge 1.0
import "../components"

// List view of the installed mods (DESIGN 12.7): one row per mod with name, version, author,
// category, type and status. The order (mod_priority) can be changed with the drag handle
// or Alt+Up / Alt+Down, but only when no filter is active (ADR-027). Texts are plain text.
ListView {
    id: root

    readonly property real rowHeight: Theme.metrics.rowH + Theme.metrics.spaceXs
    readonly property real handleW: 36
    readonly property real versionW: 80
    readonly property real authorW: 150
    readonly property real categoryW: 130
    readonly property real typeW: 90
    readonly property real statusW: 120
    readonly property real toggleW: 84
    readonly property real nameW: Math.max(120, root.width - root.handleW - root.versionW - root.authorW - root.categoryW - root.typeW - root.statusW - root.toggleW - 2 * Theme.metrics.spaceL)

    // Asks the page to open the context menu for a row delegate.
    signal contextMenuRequested(var row)

    clip: true
    boundsBehavior: Flickable.StopAtBounds
    flickableDirection: Flickable.VerticalFlick
    reuseItems: false
    // Local previews decode in milliseconds: look-ahead 0 / 320 px / one screen height per profile (ADR-050 addendum, S2).
    cacheBuffer: App.profile.preloadScreens <= 0 ? 0 : (App.profile.preloadScreens === 1 ? 320 : Math.max(0, Math.round(height)))
    model: Installed.model
    leftMargin: Theme.metrics.spaceL
    rightMargin: Theme.metrics.spaceL
    activeFocusOnTab: true
    interactive: !root.rowDragging

    // True while a row is being dragged (stops the list from scrolling).
    property bool rowDragging: false

    Accessible.role: Accessible.List
    Accessible.name: qsTr("Installed mods")

    ScrollBar.vertical: CpScrollBar {}

    header: Item {
        objectName: "listHeader"
        width: root.width - root.leftMargin - root.rightMargin
        height: Theme.metrics.rowH

        Row {
            x: root.handleW
            anchors.verticalCenter: parent.verticalCenter

            Repeater {
                model: [
                    {text: qsTr("Name"), w: root.nameW},
                    {text: qsTr("Version"), w: root.versionW},
                    {text: qsTr("Author"), w: root.authorW},
                    {text: qsTr("Category"), w: root.categoryW},
                    {text: qsTr("Type"), w: root.typeW},
                    {text: qsTr("Status"), w: root.statusW}
                ]

                CpText {
                    id: headCell

                    required property var modelData

                    width: headCell.modelData.w
                    text: headCell.modelData.text
                    typeStyle: "caption"
                    color: Theme.colors.textSecondary
                }
            }
        }
    }

    delegate: Item {
        id: slot

        required property int index
        required property string folderName
        required property string name
        required property string author
        required property string version
        required property string categoryName
        required property string modType
        required property bool modEnabled
        required property bool valid
        required property string errorText
        required property var badgeList
        required property string badgeReason
        required property bool hasConfig

        function toggle(): void {
            if (slot.valid)
                Installed.setEnabled(slot.folderName, !slot.modEnabled);
        }

        function move(target: int): void {
            if (Installed.reorderEnabled)
                Installed.moveMod(slot.folderName, target);
        }

        width: ListView.view ? ListView.view.width - root.leftMargin - root.rightMargin : 0
        height: root.rowHeight

        Control {
            id: row

            objectName: "listRow"
            width: parent.width
            height: parent.height
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            z: handleArea.drag.active ? 10 : 0

            Accessible.role: Accessible.ListItem
            Accessible.name: slot.name
            Accessible.description: slot.badgeReason

            Keys.onSpacePressed: slot.toggle()
            Keys.onReturnPressed: Installed.editMod(slot.folderName)
            Keys.onEnterPressed: Installed.editMod(slot.folderName)
            Keys.onMenuPressed: root.contextMenuRequested(slot)
            Keys.onPressed: event => {
                if (event.modifiers & Qt.AltModifier && event.key === Qt.Key_Up) {
                    slot.move(slot.index - 1);
                    event.accepted = true;
                } else if (event.modifiers & Qt.AltModifier && event.key === Qt.Key_Down) {
                    slot.move(slot.index + 1);
                    event.accepted = true;
                } else if (event.key === Qt.Key_F10 && (event.modifiers & Qt.ShiftModifier)) {
                    root.contextMenuRequested(slot);
                    event.accepted = true;
                }
            }

            background: Rectangle {
                radius: Theme.metrics.radiusS
                color: row.hovered ? Theme.colors.bgCardHover : (slot.modEnabled ? Theme.colors.bgCard : Qt.alpha(Theme.colors.bgBase, 0))
                border.width: row.visualFocus ? Theme.metrics.focusPx : (slot.modEnabled ? Theme.metrics.borderPx : 0)
                border.color: row.visualFocus ? Theme.colors.cyan400 : Theme.colors.blue500
            }

            TapHandler {
                acceptedButtons: Qt.LeftButton
                onTapped: row.forceActiveFocus(Qt.MouseFocusReason)
                onDoubleTapped: Installed.editMod(slot.folderName)
            }

            TapHandler {
                acceptedButtons: Qt.RightButton
                onTapped: {
                    row.forceActiveFocus(Qt.MouseFocusReason);
                    root.contextMenuRequested(slot);
                }
            }

            TapHandler {
                acceptedDevices: PointerDevice.TouchScreen | PointerDevice.Stylus
                longPressThreshold: 0.6
                onLongPressed: root.contextMenuRequested(slot)
            }

            MouseArea {
                id: handleArea

                objectName: "dragHandle"
                width: root.handleW
                height: parent.height
                enabled: Installed.reorderEnabled
                hoverEnabled: true
                cursorShape: Installed.reorderEnabled ? Qt.SizeVerCursor : Qt.ArrowCursor
                drag.target: row
                drag.axis: Drag.YAxis
                onPressed: root.rowDragging = true
                onReleased: {
                    root.rowDragging = false;
                    const target = Math.max(0, Math.min(root.count - 1, Math.round((slot.y + row.y) / root.rowHeight)));
                    row.y = 0;
                    slot.move(target);
                }

                CpIcon {
                    anchors.centerIn: parent
                    name: "drag-handle"
                    size: 16
                    tone: Installed.reorderEnabled ? "secondary" : "disabled"
                }

                CpToolTip {
                    visible: handleArea.containsMouse && !Installed.reorderEnabled
                    text: qsTr("Show the list without filters to change the order")
                }
            }

            Row {
                x: root.handleW
                anchors.verticalCenter: parent.verticalCenter

                CpText {
                    objectName: "listName"
                    width: root.nameW
                    text: slot.name
                    elide: Text.ElideRight
                    color: slot.modEnabled ? Theme.colors.textPrimary : Theme.colors.textSecondary
                }
                CpText {
                    width: root.versionW
                    text: slot.version
                    elide: Text.ElideRight
                    color: Theme.colors.textSecondary
                }
                CpText {
                    width: root.authorW
                    text: slot.author
                    elide: Text.ElideRight
                    color: Theme.colors.textSecondary
                }
                CpText {
                    width: root.categoryW
                    text: slot.categoryName
                    elide: Text.ElideRight
                    color: Theme.colors.textSecondary
                }
                CpText {
                    width: root.typeW
                    text: slot.modType === "pak" ? qsTr("PAK") : (slot.modType === "ue4ss-logic" ? qsTr("UE4SS Logic") : qsTr("UE4SS Script"))
                    elide: Text.ElideRight
                    color: Theme.colors.textSecondary
                }
                Item {
                    width: root.statusW
                    height: Theme.metrics.rowH

                    Row {
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Theme.metrics.spaceXs

                        Repeater {
                            model: slot.badgeList

                            Badge {
                                id: badge

                                required property string modelData

                                kind: badge.modelData.toLowerCase()
                                text: badge.modelData === "INVALID" ? qsTr("INVALID") : (badge.modelData === "UPDATE" ? qsTr("UPDATE") : (badge.modelData === "CONFLICT" ? qsTr("CONFLICT") : qsTr("UNCHECKED")))
                            }
                        }

                        CpText {
                            visible: slot.badgeList.length === 0
                            anchors.verticalCenter: parent.verticalCenter
                            text: qsTr("OK")
                            typeStyle: "small"
                            color: Theme.colors.textMuted
                        }
                    }

                    CpToolTip {
                        visible: row.hovered && text !== ""
                        text: slot.badgeReason
                    }
                }
            }

            ToggleSwitch {
                id: toggle

                objectName: "listToggle"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                enabled: slot.valid && !Installed.busy
                focusPolicy: Qt.NoFocus
                checked: slot.modEnabled
                Accessible.name: slot.name
                onToggled: Installed.setEnabled(slot.folderName, toggle.checked)

                Binding {
                    target: toggle
                    property: "checked"
                    value: slot.modEnabled
                }
            }
        }
    }
}
