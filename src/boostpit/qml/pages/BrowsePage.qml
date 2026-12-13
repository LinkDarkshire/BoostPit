pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import BoostPit.Bridge 1.0
import "../components"
import "../shell"
import "../browser"

// Browse page: search, section chips, sorting, card grid, paging and empty/error states.
// Bound to the Browser singleton (BrowserController).
Item {
    id: root

    function focusSearch(): void {
        search.forceActiveFocus();
    }

    function sortIndex(): int {
        const options = Browser.sortOptions;
        for (let i = 0; i < options.length; i++) {
            if (options[i].key === Browser.sort)
                return i;
        }
        return 0;
    }

    Component.onCompleted: Browser.start()

    Toolbar {
        id: toolbar

        objectName: "browseToolbar"
        width: parent.width

        ChipBar {
            id: sections

            objectName: "sectionChips"
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(0, parent.width - search.width - sortBox.width - 3 * Theme.metrics.spaceM)
            model: Browser.sections.map(s => ({key: s.key, text: s.label}))
            currentKey: Browser.section
            onActivated: key => Browser.setSection(key)
        }

        CpSearchField {
            id: search

            objectName: "browseSearch"
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: sortBox.left
            anchors.rightMargin: Theme.metrics.spaceM
            width: 240
            placeholderText: qsTr("Search mods")
            Accessible.name: qsTr("Search mods")
            onTextEdited: Browser.setSearch(search.text)
            onSearchRequested: query => Browser.setSearch(query)
        }

        CpComboBox {
            id: sortBox

            objectName: "sortBox"
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: parent.right
            width: 200
            textRole: "label"
            model: Browser.sortOptions
            currentIndex: root.sortIndex()
            Accessible.name: qsTr("Sort by")
            onActivated: index => Browser.setSort(Browser.sortOptions[index].key)
        }
    }

    CpProgressBar {
        objectName: "loadingBar"
        anchors.top: toolbar.bottom
        width: parent.width
        visible: Browser.state === "loading"
        indeterminate: true
    }

    GridView {
        id: grid

        objectName: "browseGrid"
        readonly property var layoutInfo: Theme.cardColumns(width)
        readonly property real cardWidth: layoutInfo[1]

        anchors.top: toolbar.bottom
        anchors.bottom: pager.top
        anchors.topMargin: Theme.metrics.spaceM
        width: parent.width
        clip: true
        leftMargin: Theme.metrics.spaceL
        // Margin minus the gap that sits inside the cell (DESIGN 5).
        rightMargin: Theme.metrics.spaceL - Theme.metrics.spaceM
        cellWidth: grid.cardWidth + Theme.metrics.spaceM
        cellHeight: Theme.metrics.browserCardH + Theme.metrics.spaceM
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        reuseItems: true
        // Look-ahead per profile (NFA-57, S2): 0 / 1 / 2 screen heights; bound to the view's own height.
        cacheBuffer: Math.max(0, Math.round(grid.height * App.profile.preloadScreens))
        model: Browser.model
        visible: Browser.state !== "empty" && Browser.state !== "error" && Browser.state !== "offline"

        ScrollBar.vertical: CpScrollBar {}

        delegate: BrowserCard {
            width: grid.cardWidth
            onOpenRequested: url => Browser.openProfile(url)
        }
    }

    EmptyState {
        objectName: "browseState"
        anchors.top: toolbar.bottom
        anchors.bottom: pager.top
        width: parent.width
        visible: !grid.visible
        iconName: Browser.state === "offline" ? "offline" : (Browser.state === "error" ? "error" : "search")
        title: Browser.state === "offline" ? qsTr("You are offline") : (Browser.state === "error" ? qsTr("Something went wrong") : qsTr("No results"))
        text: Browser.state === "empty" ? qsTr("Try another search or category.") : Browser.errorText
        actionText: Browser.canRetry ? qsTr("Retry") : ""
        onActionTriggered: Browser.retry()
    }

    Row {
        id: pager

        objectName: "pager"
        anchors.bottom: parent.bottom
        anchors.horizontalCenter: parent.horizontalCenter
        height: Browser.pageCount > 1 ? Theme.metrics.controlH + 2 * Theme.metrics.spaceS : 0
        visible: Browser.pageCount > 1
        spacing: Theme.metrics.spaceM

        CpButton {
            anchors.verticalCenter: parent.verticalCenter
            variant: "ghost"
            iconName: "chevron-left"
            enabled: Browser.page > 1
            Accessible.name: qsTr("Previous page")
            onClicked: Browser.previousPage()
        }
        CpText {
            anchors.verticalCenter: parent.verticalCenter
            text: Browser.pageLabel
            color: Theme.colors.textSecondary
        }
        CpButton {
            anchors.verticalCenter: parent.verticalCenter
            variant: "ghost"
            iconName: "chevron-right"
            enabled: Browser.page < Browser.pageCount
            Accessible.name: qsTr("Next page")
            onClicked: Browser.nextPage()
        }
    }
}
