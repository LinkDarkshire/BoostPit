pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Toolbar strip below the header (DESIGN 5): 48 px, 44 px in the compact profile.
Rectangle {
    id: root

    default property alias content: area.data

    implicitHeight: Theme.compact ? Theme.metrics.toolbarHCompact : Theme.metrics.toolbarH
    color: Theme.colors.bgSurface

    Item {
        id: area

        anchors.fill: parent
        anchors.leftMargin: Theme.metrics.spaceL
        anchors.rightMargin: Theme.metrics.spaceL
    }
}
