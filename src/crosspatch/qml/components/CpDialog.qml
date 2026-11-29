pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import CrossPatch.Bridge 1.0

// In-window modal dialog (DESIGN 6.8): AccentLine on top, title row, scrollable content,
// DialogButtonBox at the bottom. Size is limited to min(1100, 0.9 x window width) x
// min(720, 0.9 x window height); larger content scrolls vertically only.
// Esc cancels; Enter triggers the primary button unless a multi-line text field has focus
// (it consumes Enter itself) or a button has focus (that button is clicked).
Dialog {
    id: root

    // Optional title icon (24 px).
    property string iconName: ""
    property color iconColor: Theme.colors.blue400
    // Buttons: [{key, text, role: "accept" | "reject" | "action", variant}]. Defined from
    // left to right; DialogButtonBox orders them by platform convention.
    property var actions: [
        {key: "cancel", text: qsTr("Cancel"), role: "reject", variant: "secondary"},
        {key: "ok", text: qsTr("OK"), role: "accept", variant: "primary"}
    ]
    // Disables Enter and the accept button (e.g. while input is invalid).
    property bool acceptEnabled: true
    // Preferred outer width before the 90 % limit applies.
    property real preferredWidth: 480
    readonly property real maxWidth: Math.min(Theme.metrics.dialogMaxW, (root.parent ? root.parent.width : Theme.metrics.dialogMaxW) * 0.9)
    readonly property real maxHeight: Math.min(Theme.metrics.dialogMaxH, (root.parent ? root.parent.height : Theme.metrics.dialogMaxH) * 0.9)
    default property alias content: body.data
    readonly property alias buttonBox: box
    // Item that currently has the keyboard focus in the window.
    readonly property var focusedItem: focusProbe.focused
    // True while the content is taller than the viewport and scrolls.
    readonly property bool scrolls: flick.contentHeight > flick.height + 1

    // Emitted for every button, for Enter (accept key) and for Esc/outside close (reject key).
    signal actionTriggered(string key)

    property bool _resolved: false

    function actionByRole(role: string): var {
        for (const a of root.actions) {
            if (a.role === role)
                return a;
        }
        return null;
    }

    function triggerAction(action: var): void {
        root._resolved = true;
        root.actionTriggered(action.key);
        if (action.role === "accept")
            root.accept();
        else if (action.role === "reject")
            root.reject();
        else
            root.close();
    }

    function isInBody(item: var): bool {
        for (let p = item; p; p = p.parent) {
            if (p === body)
                return true;
        }
        return false;
    }

    // Initial focus: the first focusable control of the content, otherwise the primary button.
    function focusInitial(): void {
        const first = flick.nextItemInFocusChain(true);
        if (first && root.isInBody(first)) {
            first.forceActiveFocus(Qt.TabFocusReason);
            return;
        }
        for (let i = 0; i < root.actions.length; i++) {
            if (root.actions[i].role === "accept") {
                const button = actionRepeater.itemAt(i);
                if (button && button.enabled) {
                    button.forceActiveFocus(Qt.TabFocusReason);
                    return;
                }
            }
        }
        flick.forceActiveFocus();
    }

    function handleEnter(event: var): void {
        const f = focusProbe.focused;
        event.accepted = true;
        // A focused footer button fires itself; everything else triggers the primary button.
        if (f && f.objectName && f.objectName.indexOf("action_") === 0) {
            f.clicked();
            return;
        }
        const accept = root.actionByRole("accept");
        if (accept && root.acceptEnabled)
            root.triggerAction(accept);
    }

    parent: Overlay.overlay
    anchors.centerIn: Overlay.overlay
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape
    padding: Theme.metrics.spaceXl
    topPadding: Theme.metrics.spaceM
    width: Math.min(root.preferredWidth, root.maxWidth)
    height: Math.min(root.implicitHeight, root.maxHeight)

    onAboutToShow: root._resolved = false
    onOpened: root.focusInitial()
    onClosed: {
        if (!root._resolved) {
            const cancel = root.actionByRole("reject");
            root._resolved = true;
            root.actionTriggered(cancel ? cancel.key : "");
        }
    }

    enter: Transition {
        NumberAnimation {
            property: "opacity"
            from: 0
            to: 1
            duration: Theme.reducedMotion ? 0 : Theme.metrics.fastMs
        }
        NumberAnimation {
            property: "scale"
            from: 0.98
            to: 1
            duration: Theme.reducedMotion ? 0 : Theme.metrics.fastMs
            easing.type: Easing.OutCubic
        }
    }

    exit: Transition {
        NumberAnimation {
            property: "opacity"
            from: 1
            to: 0
            duration: Theme.reducedMotion ? 0 : Theme.metrics.fastMs
        }
    }

    Overlay.modal: Rectangle {
        color: Qt.alpha(Theme.colors.bgBase, 0.7)
    }

    background: Rectangle {
        radius: Theme.metrics.radiusM
        color: Theme.colors.bgOverlay
        border.width: Theme.metrics.borderPx
        border.color: Theme.colors.borderSubtle
    }

    header: Column {
        spacing: 0

        AccentLine {
            width: parent.width
        }

        Item {
            width: parent.width
            height: Theme.metrics.spaceL + Math.max(titleText.implicitHeight, 24) + Theme.metrics.spaceS

            Row {
                x: Theme.metrics.spaceXl
                y: Theme.metrics.spaceL
                width: parent.width - 2 * Theme.metrics.spaceXl
                spacing: Theme.metrics.spaceM

                CpIcon {
                    visible: root.iconName !== ""
                    anchors.verticalCenter: parent.verticalCenter
                    name: root.iconName
                    size: 24
                    color: root.iconColor
                }

                CpText {
                    id: titleText

                    objectName: "dialogTitle"
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - (root.iconName !== "" ? 24 + Theme.metrics.spaceM : 0)
                    text: root.title
                    typeStyle: "h1"
                    elide: Text.ElideRight
                }
            }
        }
    }

    contentItem: Flickable {
        id: flick

        objectName: "dialogFlick"
        Accessible.role: Accessible.Dialog
        Accessible.name: root.title
        focus: true
        clip: true
        implicitWidth: root.preferredWidth - 2 * root.padding
        implicitHeight: body.implicitHeight
        contentWidth: width
        contentHeight: body.implicitHeight
        flickableDirection: Flickable.VerticalFlick
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: CpScrollBar {}

        Keys.onReturnPressed: event => root.handleEnter(event)
        Keys.onEnterPressed: event => root.handleEnter(event)

        Item {
            id: focusProbe

            readonly property var focused: Window.activeFocusItem

            visible: false
        }

        Column {
            id: body

            width: flick.width
            spacing: Theme.metrics.spaceM
        }
    }

    footer: DialogButtonBox {
        id: box

        alignment: Qt.AlignRight
        spacing: Theme.metrics.spaceS
        padding: Theme.metrics.spaceXl
        topPadding: Theme.metrics.spaceS
        background: Item {}

        Keys.onReturnPressed: event => root.handleEnter(event)
        Keys.onEnterPressed: event => root.handleEnter(event)

        Repeater {
            id: actionRepeater

            model: root.actions

            CpButton {
                id: actionButton

                required property var modelData

                objectName: "action_" + actionButton.modelData.key
                text: actionButton.modelData.text
                variant: actionButton.modelData.variant ?? "secondary"
                enabled: actionButton.modelData.role !== "accept" || root.acceptEnabled
                DialogButtonBox.buttonRole: actionButton.modelData.role === "accept" ? DialogButtonBox.AcceptRole : (actionButton.modelData.role === "reject" ? DialogButtonBox.RejectRole : DialogButtonBox.ActionRole)
                onClicked: root.triggerAction(actionButton.modelData)
            }
        }
    }
}
