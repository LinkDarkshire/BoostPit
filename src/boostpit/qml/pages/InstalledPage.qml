pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import BoostPit.Bridge 1.0
import "../components"
import "../shell"
import "../installed"

// Installed mods page (DESIGN 5, 6.4): category chips, type filter, grid/list switch, the card
// grid or the ordered list, and the empty state. Bound to the Installed singleton.
Item {
    id: root

    readonly property bool gridMode: Installed.viewMode === "grid"
    readonly property int shown: root.gridMode ? grid.count : list.count

    function typeIndex(): int {
        const options = Installed.typeOptions;
        for (let i = 0; i < options.length; i++) {
            if (options[i].key === Installed.typeFilter)
                return i;
        }
        return 0;
    }

    Component.onCompleted: Installed.refresh()

    Connections {
        target: App

        // The mods folder may have been chosen while another tab was open.
        function onCurrentTabChanged(): void {
            if (App.currentTab === 0 && Installed.state === "empty")
                Installed.refresh();
        }
    }

    Toolbar {
        id: toolbar

        objectName: "installedToolbar"
        width: parent.width

        ChipBar {
            id: chips

            objectName: "categoryChips"
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(0, parent.width - typeBox.width - viewSwitch.width - 3 * Theme.metrics.spaceM)
            model: Installed.chips.map(c => ({key: c.key, text: c.label, iconName: c.icon, count: c.count}))
            currentKey: Installed.currentChip
            onActivated: key => Installed.selectChip(key)

            // A click replaces the binding of currentKey; the controller stays the source of truth.
            Binding {
                target: chips
                property: "currentKey"
                value: Installed.currentChip
            }
        }

        CpComboBox {
            id: typeBox

            objectName: "typeBox"
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: viewSwitch.left
            anchors.rightMargin: Theme.metrics.spaceM
            width: 160
            textRole: "label"
            model: Installed.typeOptions
            currentIndex: root.typeIndex()
            Accessible.name: qsTr("Type")
            onActivated: index => Installed.setTypeFilter(Installed.typeOptions[index].key)
        }

        Row {
            id: viewSwitch

            objectName: "viewSwitch"
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: parent.right
            spacing: Theme.metrics.spaceXs

            CpButton {
                objectName: "gridButton"
                variant: root.gridMode ? "primary" : "ghost"
                iconName: "view-grid"
                Accessible.name: qsTr("Grid view")
                onClicked: Installed.setViewMode("grid")
            }

            CpButton {
                objectName: "listButton"
                variant: root.gridMode ? "ghost" : "primary"
                iconName: "view-list"
                Accessible.name: qsTr("List view")
                onClicked: Installed.setViewMode("list")
            }
        }
    }

    CpProgressBar {
        objectName: "loadingBar"
        anchors.top: toolbar.bottom
        width: parent.width
        visible: Installed.state === "loading"
        indeterminate: true
    }

    GridView {
        id: grid

        objectName: "installedGrid"
        readonly property var layoutInfo: Theme.cardColumns(width)
        readonly property real cardWidth: layoutInfo[1]

        anchors.top: toolbar.bottom
        anchors.bottom: parent.bottom
        anchors.topMargin: Theme.metrics.spaceM
        width: parent.width
        clip: true
        leftMargin: Theme.metrics.spaceL
        // Margin minus the gap that sits inside the cell (DESIGN 5).
        rightMargin: Theme.metrics.spaceL - Theme.metrics.spaceM
        cellWidth: grid.cardWidth + Theme.metrics.spaceM
        cellHeight: Theme.metrics.cardH + Theme.metrics.spaceM
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        reuseItems: true
        // Local previews decode in milliseconds: look-ahead 0 / 320 px / one screen height per profile (ADR-050 addendum, S2).
        cacheBuffer: App.profile.preloadScreens <= 0 ? 0 : (App.profile.preloadScreens === 1 ? 320 : Math.max(0, Math.round(height)))
        model: Installed.model
        visible: root.gridMode && Installed.state === "ready"

        ScrollBar.vertical: CpScrollBar {}

        delegate: InstalledModCard {
            id: card

            width: grid.cardWidth
            onContextMenuRequested: menu.openFor(card)
        }
    }

    InstalledList {
        id: list

        objectName: "installedList"
        anchors.top: toolbar.bottom
        anchors.bottom: parent.bottom
        anchors.topMargin: Theme.metrics.spaceM
        width: parent.width
        visible: !root.gridMode && Installed.state === "ready"
        onContextMenuRequested: row => menu.openFor(row)
    }

    EmptyState {
        objectName: "installedEmpty"
        anchors.top: toolbar.bottom
        anchors.bottom: parent.bottom
        width: parent.width
        visible: Installed.state === "empty"
        iconName: "folder-open"
        title: qsTr("No mods installed yet")
        text: qsTr("Mods you install appear here. Browse GameBanana to find some.")
        actionText: qsTr("Browse mods")
        onActionTriggered: App.setCurrentTab(1)
    }

    EmptyState {
        objectName: "installedNoMatch"
        anchors.top: toolbar.bottom
        anchors.bottom: parent.bottom
        width: parent.width
        visible: Installed.state === "ready" && root.shown === 0
        iconName: "filter"
        title: qsTr("No mods match this filter")
        text: qsTr("Pick another category or type.")
    }

    InstalledMenu {
        id: menu
    }
}
