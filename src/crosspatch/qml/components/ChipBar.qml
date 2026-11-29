pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Exclusive chip row (DESIGN 6.3). Chips that do not fit are moved into a "+N" menu; there is
// no horizontal scrolling. Keyboard: Left/Right move the selection, Home/End jump.
Control {
    id: root

    // Entries: [{key: string, text: string, iconName?: string, count?: int}].
    property var model: []
    // Key of the active entry; "" when the model is empty.
    property string currentKey: root.model.length > 0 ? root.model[0].key : ""
    // Number of chips shown in the row; the rest sits in the overflow menu.
    property int visibleCount: root.model.length
    readonly property int currentIndex: root.indexOfKey(root.currentKey)
    readonly property int overflowCount: Math.max(0, root.model.length - root.visibleCount)
    readonly property var overflowItems: root.model.slice(root.visibleCount)

    // Emitted when the user selects an entry.
    signal activated(string key)

    function indexOfKey(key: string): int {
        for (let i = 0; i < root.model.length; i++) {
            if (root.model[i].key === key)
                return i;
        }
        return -1;
    }

    function select(key: string): void {
        if (key === root.currentKey)
            return;
        root.currentKey = key;
        root.activated(key);
    }

    function selectIndex(index: int): void {
        if (root.model.length === 0)
            return;
        const clamped = Math.max(0, Math.min(root.model.length - 1, index));
        root.select(root.model[clamped].key);
    }

    function relayout(): void {
        const n = root.model.length;
        const gap = row.spacing;
        let total = 0;
        for (let i = 0; i < n; i++) {
            const chip = repeater.itemAt(i);
            total += (chip ? chip.implicitWidth : 0) + (i > 0 ? gap : 0);
        }
        if (total <= root.width || n === 0) {
            root.visibleCount = n;
            return;
        }
        // Slack for an overflow counter that gains a digit.
        const reserve = moreChip.implicitWidth + gap + Theme.metrics.spaceM;
        let used = 0;
        let fit = 0;
        for (let i = 0; i < n; i++) {
            const chip = repeater.itemAt(i);
            const w = (chip ? chip.implicitWidth : 0) + (i > 0 ? gap : 0);
            if (used + w + reserve > root.width)
                break;
            used += w;
            fit++;
        }
        root.visibleCount = fit;
    }

    implicitHeight: Theme.metrics.chipH + 2 * Theme.metrics.spaceXs
    implicitWidth: row.implicitWidth
    padding: 0
    focusPolicy: Qt.StrongFocus

    Accessible.role: Accessible.Grouping
    Accessible.name: qsTr("Categories")

    onWidthChanged: Qt.callLater(root.relayout)
    onModelChanged: Qt.callLater(root.relayout)
    Component.onCompleted: Qt.callLater(root.relayout)

    Keys.onLeftPressed: root.selectIndex(root.currentIndex - 1)
    Keys.onRightPressed: root.selectIndex(root.currentIndex + 1)
    Keys.onUpPressed: root.selectIndex(root.currentIndex - 1)
    Keys.onDownPressed: root.selectIndex(root.currentIndex + 1)
    Keys.onPressed: event => {
        if (event.key === Qt.Key_Home) {
            root.selectIndex(0);
            event.accepted = true;
        } else if (event.key === Qt.Key_End) {
            root.selectIndex(root.model.length - 1);
            event.accepted = true;
        }
    }

    contentItem: Row {
        id: row

        // Each chip carries a 4 px hit margin per side, which yields the 8 px gap.
        spacing: 0

        Repeater {
            id: repeater

            model: root.model

            Chip {
                id: chip

                required property var modelData
                required property int index

                objectName: "chip_" + chip.modelData.key
                visible: chip.index < root.visibleCount
                text: chip.modelData.text
                iconName: chip.modelData.iconName !== undefined ? chip.modelData.iconName : ""
                count: chip.modelData.count !== undefined ? chip.modelData.count : -1
                checked: chip.modelData.key === root.currentKey
                focusPolicy: Qt.NoFocus
                forceState: chip.checked && root.visualFocus ? "focus" : ""
                onImplicitWidthChanged: Qt.callLater(root.relayout)
                onClicked: {
                    root.forceActiveFocus(Qt.MouseFocusReason);
                    root.select(chip.modelData.key);
                }
            }
        }

        Chip {
            id: moreChip

            objectName: "overflowChip"
            visible: root.overflowCount > 0
            text: "+" + root.overflowCount
            iconName: ""
            checked: root.currentIndex >= root.visibleCount
            focusPolicy: Qt.NoFocus
            onClicked: overflowMenu.popup(moreChip, 0, moreChip.height + 2)
        }
    }

    Menu {
        id: overflowMenu

        objectName: "overflowMenu"

        background: Rectangle {
            implicitWidth: Theme.metrics.cardMinW
            radius: Theme.metrics.radiusM
            color: Theme.colors.bgOverlay
            border.width: Theme.metrics.borderPx
            border.color: Theme.colors.borderSubtle
        }

        Repeater {
            model: root.overflowItems

            MenuItem {
                id: menuItem

                required property var modelData

                text: menuItem.modelData.text
                highlighted: menuItem.modelData.key === root.currentKey
                onTriggered: root.select(menuItem.modelData.key)

                contentItem: CpText {
                    text: menuItem.text
                    typeStyle: "body"
                    color: menuItem.highlighted ? Theme.colors.gold400 : Theme.colors.textPrimary
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                }

                background: Rectangle {
                    implicitHeight: Theme.metrics.rowH
                    color: menuItem.hovered ? Theme.colors.bgCardHover : Qt.alpha(Theme.colors.bgBase, 0)
                }
            }
        }
    }
}
