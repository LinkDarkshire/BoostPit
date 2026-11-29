pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Drop-down list, 36 px high, in the style of CpTextField and CpMenu.
ComboBox {
    id: root

    implicitHeight: Theme.metrics.controlH
    implicitWidth: Theme.metrics.cardMinW
    hoverEnabled: true
    leftPadding: Theme.metrics.spaceM
    rightPadding: Theme.metrics.controlH

    Accessible.role: Accessible.ComboBox

    // A focused ComboBox consumes Enter by design (QtQuick ComboBox cannot pass it on): with
    // a closed popup Enter opens the list, with an open popup the highlighted entry is applied.
    // Inside a CpDialog, Tab leads to the buttons.
    // True between the Enter press that opened the list and its release.
    property bool _enterOpened: false

    onActiveFocusChanged: root._enterOpened = false

    Keys.priority: Keys.BeforeItem
    Keys.onReturnPressed: event => {
        const wasOpen = root.popup.visible;
        if (!wasOpen) {
            root._enterOpened = true;
            root.popup.open();
        }
        event.accepted = !wasOpen;
    }
    Keys.onReleased: event => {
        // The native release handler would close the list that Enter just opened.
        if (root._enterOpened && (event.key === Qt.Key_Return || event.key === Qt.Key_Enter)) {
            root._enterOpened = false;
            event.accepted = true;
        }
    }
    Keys.onEnterPressed: event => {
        const wasOpen = root.popup.visible;
        if (!wasOpen) {
            root._enterOpened = true;
            root.popup.open();
        }
        event.accepted = !wasOpen;
    }

    delegate: ItemDelegate {
        id: item

        required property var modelData
        required property int index

        width: root.width
        height: Theme.metrics.rowH
        padding: 0
        highlighted: root.highlightedIndex === item.index

        contentItem: CpText {
            leftPadding: Theme.metrics.spaceM
            text: root.textRole ? (item.modelData[root.textRole] ?? "") : item.modelData
            color: item.highlighted ? Theme.colors.gold400 : Theme.colors.textPrimary
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }

        background: Rectangle {
            color: item.hovered || item.highlighted ? Theme.colors.bgCardHover : Qt.alpha(Theme.colors.bgBase, 0)
        }
    }

    indicator: CpIcon {
        x: root.width - width - Theme.metrics.spaceM
        y: (root.height - height) / 2
        name: "chevron-down"
        size: 16
        tone: root.enabled ? "secondary" : "disabled"
    }

    contentItem: CpText {
        text: root.displayText
        color: root.enabled ? Theme.colors.textPrimary : Theme.colors.textDisabled
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    background: Rectangle {
        radius: Theme.metrics.radiusS
        color: Theme.colors.bgInput
        border.width: root.visualFocus ? Theme.metrics.focusPx : Theme.metrics.borderPx
        border.color: !root.enabled ? Theme.colors.borderSubtle : (root.visualFocus || root.hovered || root.popup.visible ? Theme.colors.cyan400 : Theme.colors.borderStrong)
    }

    popup: Popup {
        objectName: "comboPopup"

        y: root.height + Theme.metrics.spaceXs
        width: root.width
        implicitHeight: Math.min(contentItem.implicitHeight + 2 * Theme.metrics.spaceXs, Theme.metrics.rowH * 8)
        padding: Theme.metrics.spaceXs

        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: root.popup.visible ? root.delegateModel : null
            currentIndex: root.highlightedIndex

            ScrollBar.vertical: CpScrollBar {}
        }

        background: Rectangle {
            radius: Theme.metrics.radiusM
            color: Theme.colors.bgOverlay
            border.width: Theme.metrics.borderPx
            border.color: Theme.colors.borderSubtle
        }
    }
}
