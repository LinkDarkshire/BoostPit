pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0
import "../components"

// Bottom bar (DESIGN 5): profile selection, number of unapplied changes, Apply and the
// Save & Launch call to action. In the compact profile (56 px) the status text moves in here.
Rectangle {
    id: root

    readonly property string pendingText: App.pendingChanges === 1 ? qsTr("1 change not applied") : qsTr("%n changes not applied", "", App.pendingChanges)

    implicitHeight: Theme.compact ? Theme.metrics.bottomHCompact : Theme.metrics.bottomH
    color: Theme.colors.bgBase

    AccentLine {
        width: parent.width
    }

    CpText {
        id: profileLabel

        x: Theme.metrics.spaceL
        anchors.verticalCenter: parent.verticalCenter
        text: qsTr("Profile")
        color: Theme.colors.textSecondary
    }

    CpComboBox {
        id: profileBox

        objectName: "profileBox"
        x: profileLabel.x + profileLabel.width + Theme.metrics.spaceS
        anchors.verticalCenter: parent.verticalCenter
        width: 180
        model: App.profiles
        currentIndex: Math.max(0, App.profiles.indexOf(App.activeProfile))
        enabled: App.profiles.length > 0 && !App.busy
        Accessible.name: qsTr("Profile")
        onActivated: index => App.setProfile(App.profiles[index])
    }

    Column {
        x: profileBox.x + profileBox.width + Theme.metrics.spaceXl
        anchors.verticalCenter: parent.verticalCenter
        width: Math.max(0, applyButton.x - x - Theme.metrics.spaceL)

        CpText {
            objectName: "pendingText"
            width: parent.width
            visible: App.pendingChanges > 0
            text: root.pendingText
            color: Theme.colors.warning400
            elide: Text.ElideRight
        }

        CpText {
            objectName: "compactStatus"
            width: parent.width
            visible: Theme.compact && App.statusText !== ""
            text: App.statusText
            typeStyle: "small"
            color: Theme.colors.textSecondary
            elide: Text.ElideRight
        }
    }

    CpButton {
        id: applyButton

        objectName: "applyButton"
        x: launchButton.x - width - Theme.metrics.spaceM
        anchors.verticalCenter: parent.verticalCenter
        text: qsTr("Apply")
        enabled: App.pendingChanges > 0 && !App.busy
        onClicked: App.apply()
    }

    SpeedButton {
        id: launchButton

        objectName: "launchButton"
        x: parent.width - width - Theme.metrics.spaceL
        anchors.verticalCenter: parent.verticalCenter
        text: qsTr("Save & Launch")
        iconName: "launch"
        enabled: !App.busy
        onClicked: App.saveAndLaunch()
    }
}
