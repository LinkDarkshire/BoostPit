pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Message or question dialog (DESIGN 6.8): icon per kind, plain-language text and optional
// "Details..." with a log excerpt. With several buttons the first one is the default (Enter),
// the last one is chosen by Esc. answered() reports the label of the chosen button.
CpDialog {
    id: root

    // "info", "warning", "error" or "question".
    property string kind: "info"
    property string text: ""
    property string details: ""
    // Button labels; one entry is a plain acknowledgement.
    property var buttons: [qsTr("OK")]
    // Id of the Dialogs request that is being answered ("" for plain messages).
    property string requestId: ""
    property bool detailsVisible: false

    // Emitted once per display with the id and the chosen label ("" if dismissed).
    signal answered(string requestId, string button)

    function iconFor(kind: string): string {
        return ["info", "warning", "error", "question"].indexOf(kind) >= 0 ? kind : "info";
    }

    function colorFor(kind: string): color {
        switch (kind) {
        case "warning":
            return Theme.colors.warning400;
        case "error":
            return Theme.colors.danger400;
        default:
            return Theme.colors.blue400;
        }
    }

    function buildActions(labels: var): var {
        const list = [];
        for (let i = 0; i < labels.length; i++) {
            const first = i === 0;
            const last = i === labels.length - 1 && labels.length > 1;
            list.push({
                key: labels[i],
                text: labels[i],
                role: first ? "accept" : (last ? "reject" : "action"),
                variant: first ? "primary" : "secondary"
            });
        }
        return list;
    }

    function showMessage(kind: string, title: string, text: string, details: string): void {
        root.requestId = "";
        root.kind = kind;
        root.title = title;
        root.text = text;
        root.details = details;
        root.buttons = [qsTr("OK")];
        root.detailsVisible = false;
        root.open();
    }

    function showQuestion(requestId: string, title: string, text: string, buttons: var): void {
        root.requestId = requestId;
        root.kind = "question";
        root.title = title;
        root.text = text;
        root.details = "";
        root.buttons = buttons;
        root.detailsVisible = false;
        root.open();
    }

    iconName: root.iconFor(root.kind)
    iconColor: root.colorFor(root.kind)
    actions: root.buildActions(root.buttons)

    onActionTriggered: key => {
        // A single-button dialog counts Esc as acknowledgement of that button.
        const answer = (key === "" && root.buttons.length === 1) ? root.buttons[0] : key;
        root.answered(root.requestId, answer);
    }

    CpText {
        objectName: "messageText"
        width: parent.width
        text: root.text
        wrapMode: Text.Wrap
    }

    CpButton {
        objectName: "detailsButton"
        visible: root.details !== ""
        text: root.detailsVisible ? qsTr("Hide details") : qsTr("Details...")
        variant: "ghost"
        iconName: root.detailsVisible ? "chevron-down" : "chevron-right"
        onClicked: root.detailsVisible = !root.detailsVisible
    }

    CpTextArea {
        objectName: "detailsText"
        visible: root.detailsVisible && root.details !== ""
        width: parent.width
        height: Theme.metrics.controlH * 5
        text: root.details
        readOnly: true
        Accessible.name: qsTr("Details")
    }
}
