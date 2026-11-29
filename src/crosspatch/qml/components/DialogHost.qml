pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Shows the requests of the Dialogs bridge one after another in a MessageDialog.
// Place one instance in Main.qml.
Item {
    id: root

    // Requests that arrived while a dialog was open.
    property var queue: []
    readonly property alias current: dialog

    function enqueue(request: var): void {
        root.queue = [...root.queue, request];
        root.showNext();
    }

    function showNext(): void {
        if (dialog.visible || root.queue.length === 0)
            return;
        const next = root.queue[0];
        root.queue = root.queue.slice(1);
        if (next.requestId !== "")
            dialog.showQuestion(next.requestId, next.title, next.text, next.buttons);
        else
            dialog.showMessage(next.kind, next.title, next.text, next.details);
    }

    MessageDialog {
        id: dialog

        objectName: "hostDialog"

        onAnswered: (requestId, button) => {
            if (requestId !== "")
                Dialogs.answer(requestId, button);
        }
        onClosed: Qt.callLater(root.showNext)
    }

    Connections {
        target: Dialogs

        function onMessageRequested(kind: string, title: string, text: string, details: string): void {
            root.enqueue({kind: kind, title: title, text: text, details: details, requestId: "", buttons: []});
        }

        function onQuestionRequested(requestId: string, title: string, text: string, buttons: var): void {
            root.enqueue({kind: "question", title: title, text: text, details: "", requestId: requestId, buttons: buttons});
        }
    }
}
