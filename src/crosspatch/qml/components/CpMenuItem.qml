pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Menu entry for CpMenu: 36 px high, optional icon, check mark for checkable entries.
MenuItem {
    id: root

    property string iconName: ""
    // Marks a destructive entry (danger color).
    property bool destructive: false
    readonly property color textColor: !root.enabled ? Theme.colors.textDisabled : (root.destructive ? Theme.colors.danger400 : (root.highlighted ? Theme.colors.gold400 : Theme.colors.textPrimary))

    implicitHeight: Theme.metrics.rowH
    implicitWidth: row.implicitWidth + 2 * Theme.metrics.spaceM
    padding: 0

    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight

        Row {
            id: row

            anchors.verticalCenter: parent.verticalCenter
            x: Theme.metrics.spaceM
            spacing: Theme.metrics.spaceS

            CpIcon {
                visible: root.iconName !== "" || root.checked
                anchors.verticalCenter: parent.verticalCenter
                name: root.checked ? "check" : root.iconName
                size: 16
                color: root.textColor
            }

            CpText {
                anchors.verticalCenter: parent.verticalCenter
                text: root.text
                color: root.textColor
                elide: Text.ElideRight
            }
        }
    }

    background: Rectangle {
        color: root.hovered || root.visualFocus ? Theme.colors.bgCardHover : Qt.alpha(Theme.colors.bgBase, 0)
    }
}
