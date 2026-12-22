import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts

import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCMUtils

import "../code/history.js" as History

KCMUtils.SimpleKCM {
    id: page

    // Plasma fills cfg_* with configuration values and reads them back on apply.
    property alias cfg_backendUrl: backendUrlField.text
    property alias cfg_deviceIp: deviceIpField.text
    property alias cfg_cloudUsername: cloudUsernameField.text
    property alias cfg_savePasswordInWidget: savePasswordCheck.checked
    // cfg_currencySymbol is a plain property (not an editText alias):
    // setting editText does not update the ComboBox currentIndex, so we
    // synchronize manually in Component.onCompleted and on edit.
    property string cfg_currencySymbol: ""
    property alias cfg_refreshSeconds: refreshSpin.value
    property alias cfg_barCount: barCountSpin.value
    property alias cfg_maxPowerW: maxPowerSpin.value
    property alias cfg_popupWidth: popupWidthSpin.value
    property alias cfg_popupHeight: popupHeightSpin.value
    property real cfg_pricePerKwh
    // The password is deliberately NOT a field alias: it reaches cfg_* (and disk) only
    // when the user checks savePasswordInWidget. By default it goes exclusively
    // to the backend keyring via POST /password and the field is cleared.
    property string cfg_cloudPassword: ""

    property string backendStatusText: ""
    property bool backendStatusOk: false
    // Guard against wiping the saved configuration while the page loads:
    // field handlers only run after Component.onCompleted.
    property bool settingsReady: false

    // Plasma 6 also passes default values as cfg_*Default.
    property string cfg_backendUrlDefault: "http://127.0.0.1:8787"
    property string cfg_deviceIpDefault: ""
    property string cfg_cloudUsernameDefault: ""
    property string cfg_cloudPasswordDefault: ""
    property bool cfg_savePasswordInWidgetDefault: false
    property string cfg_currencySymbolDefault: "zł"
    property int cfg_refreshSecondsDefault: 5
    property int cfg_barCountDefault: 12
    property int cfg_maxPowerWDefault: 0
    property int cfg_popupWidthDefault: 900
    property int cfg_popupHeightDefault: 860
    property real cfg_pricePerKwhDefault: 1.30

    // The SpinBox works on integers, so the price is scaled by 10000
    // (four decimal places).
    readonly property int priceFactor: 10000

    // ---- backend communication (POST /config, /password, /restart) -----------

    function backendBase() {
        return backendUrlField.text.replace(/\/+$/, "")
    }

    function setBackendStatus(text, ok) {
        page.backendStatusText = text
        page.backendStatusOk = ok
    }

    function requestJson(method, path, payload, onOk, onFail) {
        const xhr = new XMLHttpRequest()
        let finished = false
        xhr.timeout = 8000
        xhr.ontimeout = function () {
            if (!finished) {
                finished = true
                onFail(i18n("Timed out waiting for backend"))
            }
        }
        xhr.onreadystatechange = function () {
            if (xhr.readyState !== XMLHttpRequest.DONE || finished) {
                return
            }
            finished = true
            if (xhr.status !== 200) {
                let message = xhr.status === 0
                    ? i18n("Backend does not respond")
                    : i18n("Backend error (HTTP %1)", xhr.status)
                if (xhr.status > 0 && xhr.responseText) {
                    try {
                        const err = JSON.parse(xhr.responseText)
                        if (err && err.error) {
                            message = err.error
                        }
                    } catch (e) {
                        // keep the generic HTTP message
                    }
                }
                onFail(message)
                return
            }
            let data = {}
            if (xhr.responseText) {
                try {
                    data = JSON.parse(xhr.responseText)
                } catch (e) {
                    onFail(i18n("Invalid backend response"))
                    return
                }
            }
            onOk(data)
        }
        xhr.open(method, backendBase() + path)
        if (method === "POST") {
            xhr.setRequestHeader("Content-Type", "application/json")
            xhr.send(JSON.stringify(payload || {}))
        } else {
            xhr.send()
        }
    }

    function fetchBackendConfig() {
        requestJson("GET", "/config", null, function (data) {
            if (!deviceIpField.text && data.ip) {
                deviceIpField.text = data.ip
            }
            if (!cloudUsernameField.text && data.username) {
                cloudUsernameField.text = data.username
            }
        }, function () {
            // the backend may be offline; the fields stay empty
        })
    }

    function doRestartBackend() {
        requestJson("POST", "/restart", {}, function () {
            setBackendStatus(i18n("Backend is restarting… wait a few seconds and refresh the widget."), true)
        }, function (message) {
            setBackendStatus(message, false)
        })
    }

    function saveToBackend() {
        setBackendStatus("", true)
        const ip = deviceIpField.text.trim()
        const user = cloudUsernameField.text.trim()
        const password = passwordField.text
        const configPayload = {}
        if (ip.length > 0) {
            configPayload.ip = ip
        }
        if (user.length > 0) {
            configPayload.username = user
        }
        const afterPassword = function () {
            if (!savePasswordCheck.checked) {
                passwordField.text = ""
                page.cfg_cloudPassword = ""
            }
            if (restartCheck.checked) {
                doRestartBackend()
            } else {
                setBackendStatus(i18n("Saved to the backend. The address and login take effect after a backend restart."), true)
            }
        }
        const afterConfig = function () {
            if (password.length > 0) {
                const passwordPayload = { password: password }
                if (user.length > 0) {
                    passwordPayload.username = user
                }
                requestJson("POST", "/password", passwordPayload, afterPassword,
                            function (message) { setBackendStatus(message, false) })
            } else {
                afterPassword()
            }
        }
        if (Object.keys(configPayload).length > 0) {
            requestJson("POST", "/config", configPayload, afterConfig,
                        function (message) { setBackendStatus(message, false) })
        } else if (password.length > 0) {
            afterConfig()
        } else {
            setBackendStatus(i18n("Fill in the socket address, login or password."), false)
        }
    }

    Component.onCompleted: {
        if (savePasswordCheck.checked) {
            passwordField.text = page.cfg_cloudPassword
        }
        const currencyIndex = History.CURRENCIES.indexOf(page.cfg_currencySymbol)
        if (currencyIndex >= 0) {
            currencyField.currentIndex = currencyIndex
        } else {
            currencyField.currentIndex = -1
            currencyField.editText = page.cfg_currencySymbol
        }
        fetchBackendConfig()
        page.settingsReady = true
    }

    // Text fields deliberately without Layout.minimumWidth/fillWidth: content wider
    // than the settings window makes the KCM container scroll horizontally to
    // the focused field (the window "slides in from the right" on every click).
    Kirigami.FormLayout {
        QQC2.SpinBox {
            id: priceSpin

            Kirigami.FormData.label: i18n("Price per 1 kWh:")

            from: 0
            to: 100 * page.priceFactor
            stepSize: page.priceFactor / 100
            editable: true
            value: Math.round(page.cfg_pricePerKwh * page.priceFactor)

            validator: DoubleValidator {
                bottom: priceSpin.from / page.priceFactor
                top: priceSpin.to / page.priceFactor
                decimals: 4
                locale: priceSpin.locale.name
            }
            textFromValue: (value, locale) => Number(value / page.priceFactor).toLocaleString(locale, "f", 4)
            valueFromText: (text, locale) => {
                try {
                    return Math.round(Number.fromLocaleString(locale, text) * page.priceFactor)
                } catch (e) {
                    return priceSpin.value
                }
            }
            onValueModified: page.cfg_pricePerKwh = value / page.priceFactor
        }

        QQC2.ComboBox {
            id: currencyField

            Kirigami.FormData.label: i18n("Currency symbol:")
            // List as in the user's currency screenshot; editable also allows
            // entering a custom symbol from outside the list.
            editable: true
            model: History.CURRENCIES
            onEditTextChanged: {
                if (page.settingsReady) {
                    page.cfg_currencySymbol = editText
                }
            }
        }

        Item {
            Kirigami.FormData.isSection: true
        }

        QQC2.TextField {
            id: backendUrlField

            Kirigami.FormData.label: i18n("Backend address:")
            placeholderText: "http://127.0.0.1:8787"
        }

        Item {
            Kirigami.FormData.isSection: true
        }

        QQC2.TextField {
            id: deviceIpField

            Kirigami.FormData.label: i18n("Socket address (IP):")
            placeholderText: "e.g. 192.168.0.50"
        }

        QQC2.TextField {
            id: cloudUsernameField

            Kirigami.FormData.label: i18n("Login (e-mail):")
            placeholderText: i18n("e.g. me@example.com")
        }

        QQC2.TextField {
            id: passwordField

            Kirigami.FormData.label: i18n("Password:")
            echoMode: TextInput.Password
            onTextChanged: {
                if (page.settingsReady && savePasswordCheck.checked) {
                    page.cfg_cloudPassword = text
                }
            }
        }

        QQC2.CheckBox {
            id: savePasswordCheck

            text: i18n("Also save the password in the widget (not recommended)")
            onCheckedChanged: {
                if (!page.settingsReady) {
                    return
                }
                if (checked) {
                    page.cfg_cloudPassword = passwordField.text
                } else {
                    page.cfg_cloudPassword = ""
                    passwordField.text = ""
                }
            }
        }

        Kirigami.InlineMessage {
            visible: savePasswordCheck.checked || passwordField.text.length > 0
            type: Kirigami.MessageType.Warning
            text: i18n("Warning: the checked password will be saved in the widget configuration as plain text. Any local process and any backup of the user profile will be able to read it. Without the check, the password goes only to the backend KWallet and the field will be cleared.")
        }

        QQC2.CheckBox {
            id: restartCheck

            checked: true
            text: i18n("Restart backend after saving")
        }

        RowLayout {
            spacing: Kirigami.Units.smallSpacing

            QQC2.Button {
                text: i18n("Save to backend")
                icon.name: "document-save"
                onClicked: page.saveToBackend()
            }

            QQC2.Button {
                text: i18n("Restart backend")
                icon.name: "view-refresh"
                onClicked: page.doRestartBackend()
            }
        }

        QQC2.Label {
            wrapMode: Text.WordWrap
            visible: page.backendStatusText.length > 0
            color: page.backendStatusOk ? Kirigami.Theme.positiveTextColor
                                          : Kirigami.Theme.negativeTextColor
            text: page.backendStatusText
        }

        QQC2.Label {
            wrapMode: Text.WordWrap
            opacity: 0.75
            text: i18n("Changing the address, login or password in the fields above sends nothing — click “Save to backend”.")
        }

        QQC2.SpinBox {
            id: refreshSpin

            Kirigami.FormData.label: i18n("Reading refresh (s):")
            from: 1
            to: 60
            editable: true
        }

        QQC2.SpinBox {
            id: barCountSpin

            Kirigami.FormData.label: i18n("Number of bars in the icon:")
            from: 4
            to: 48
            editable: true
        }

        QQC2.SpinBox {
            id: maxPowerSpin

            Kirigami.FormData.label: i18n("Chart 100% scale (W, 0 = auto):")
            from: 0
            to: 20000
            stepSize: 50
            editable: true
        }

        QQC2.SpinBox {
            id: popupWidthSpin

            Kirigami.FormData.label: i18n("History window width (px):")
            from: 360
            to: 2400
            stepSize: 50
            editable: true
        }

        QQC2.SpinBox {
            id: popupHeightSpin

            Kirigami.FormData.label: i18n("History window height (px):")
            from: 360
            to: 1600
            stepSize: 50
            editable: true
        }
    }
}
