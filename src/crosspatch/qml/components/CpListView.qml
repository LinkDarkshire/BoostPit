pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Vertical list with 36 px rows (DESIGN 6.1). The default delegate shows the entries of an
// array model (strings or objects with "text"). Up/Down move, Enter emits activated.
ListView {
    id: root

    // Emitted on double click or Enter for the row index.
    signal activated(int index)

    clip: true
    boundsBehavior: Flickable.StopAtBounds
    flickableDirection: Flickable.VerticalFlick
    keyNavigationEnabled: true
    activeFocusOnTab: true
    currentIndex: -1
    reuseItems: true

    Accessible.role: Accessible.List

    ScrollBar.vertical: CpScrollBar {}

    Keys.onReturnPressed: {
        if (root.currentIndex >= 0)
            root.activated(root.currentIndex);
    }

    delegate: ItemDelegate {
        id: row

        required property var modelData
        required property int index

        width: ListView.view ? ListView.view.width : 0
        height: Theme.metrics.rowH
        padding: 0
        highlighted: ListView.isCurrentItem
        onClicked: root.currentIndex = row.index
        onDoubleClicked: root.activated(row.index)

        contentItem: CpText {
            leftPadding: Theme.metrics.spaceM
            text: typeof row.modelData === "object" ? (row.modelData.text ?? "") : row.modelData
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }

        background: Rectangle {
            radius: Theme.metrics.radiusS
            color: row.highlighted ? Theme.colors.bgSelected : (row.hovered ? Theme.colors.bgCardHover : Qt.alpha(Theme.colors.bgBase, 0))
            border.width: row.visualFocus ? Theme.metrics.focusPx : 0
            border.color: Theme.colors.cyan400
        }
    }
}
