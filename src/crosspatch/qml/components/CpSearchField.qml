pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Search input with magnifier and clear button. Esc clears; Enter emits searchRequested.
CpTextField {
    id: root

    // Emitted on Enter and when the field is cleared with the button.
    signal searchRequested(string query)

    leadingInset: 20 + Theme.metrics.spaceS
    trailingInset: clearButton.visible ? clearButton.width : 0
    placeholderText: qsTr("Search")

    Accessible.role: Accessible.EditableText
    Accessible.name: root.placeholderText

    onAccepted: root.searchRequested(root.text)
    Keys.onEscapePressed: event => {
        if (root.text !== "") {
            root.clear();
            root.searchRequested("");
            event.accepted = true;
        } else {
            event.accepted = false;
        }
    }

    CpIcon {
        x: Theme.metrics.spaceM
        anchors.verticalCenter: parent.verticalCenter
        name: "search"
        size: 20
        tone: root.activeFocus ? "active" : "secondary"
    }

    CpButton {
        id: clearButton

        objectName: "clearButton"
        visible: root.text !== ""
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: Theme.metrics.controlH
        height: Theme.metrics.controlH
        variant: "ghost"
        iconName: "close"
        focusPolicy: Qt.NoFocus
        Accessible.name: qsTr("Clear search")
        onClicked: {
            root.clear();
            root.searchRequested("");
            root.forceActiveFocus();
        }
    }
}
