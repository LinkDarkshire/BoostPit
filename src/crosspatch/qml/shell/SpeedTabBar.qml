pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Tab bar of the main window (DESIGN 6.2): slanted tabs with a 3 px gold underline that glides
// to the active tab (160 ms, no animation with reduced motion).
Item {
    id: root

    // Tab labels (already translated).
    property var tabs: []
    property int currentIndex: 0

    signal tabRequested(int index)

    implicitWidth: row.implicitWidth
    implicitHeight: Theme.metrics.tabH

    Accessible.role: Accessible.PageTabList

    Row {
        id: row

        spacing: Theme.metrics.spaceXs

        Repeater {
            id: repeater

            model: root.tabs

            SpeedTabButton {
                id: tab

                required property string modelData
                required property int index

                objectName: "tab_" + tab.index
                text: tab.modelData
                active: tab.index === root.currentIndex
                onClicked: root.tabRequested(tab.index)
            }
        }
    }

    Rectangle {
        id: underline

        readonly property var current: repeater.itemAt(root.currentIndex)

        objectName: "tabUnderline"
        visible: current !== null
        y: root.height - height
        height: 3
        color: Theme.colors.gold400
        width: current ? current.width - current.skew : 0
        x: current ? current.x + current.skew / 2 : 0

        Behavior on x {
            enabled: !Theme.reducedMotion

            NumberAnimation {
                duration: Theme.metrics.mediumMs
                easing.type: Easing.OutCubic
            }
        }

        Behavior on width {
            enabled: !Theme.reducedMotion

            NumberAnimation {
                duration: Theme.metrics.mediumMs
                easing.type: Easing.OutCubic
            }
        }
    }
}
