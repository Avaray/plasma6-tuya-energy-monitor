import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Effects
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
    // Plain cfg_* properties for the spin boxes (not aliases): each spin binds
    // its value to the property, writes back on user modification, and commits
    // typed text on focus loss — so Apply always reads committed values.
    property int cfg_refreshSeconds: 5
    property int cfg_barCount: 4
    // Popup live-chart bar count, synced from the combo box.
    property int cfg_liveBarCount: 64
    // Bar coloring scope ("off"/"both"/"tray"/"popup"), synced from the
    // combo box index like cfg_language.
    property string cfg_barColoring: "off"
    property int cfg_maxPowerW: 0
    property bool cfg_chartScaleUsePeak: false
    property real cfg_pricePerKwh
    // The password is deliberately NOT a field alias: it reaches cfg_* (and disk) only
    // when the user checks savePasswordInWidget. By default it goes exclusively
    // to the backend keyring via POST /password and the field is cleared.
    property string cfg_cloudPassword: ""
    // Widget UI language ("en" default or "pl"), synced from the language
    // ComboBox in Component.onCompleted / onCurrentIndexChanged.
    property string cfg_language: "en"

    property string backendStatusText: ""
    // Displayed historical peak ("1234 W" or "—" when none/backend offline).
    property string peakText: "—"
    property bool backendStatusOk: false
    // Plugs found by the last /discover scan (public fields only) and whether
    // a scan is currently running.
    property var foundPlugs: []
    property bool discovering: false
    // Guard against wiping the saved configuration while the page loads:
    // field handlers only run after Component.onCompleted.
    property bool settingsReady: false

    // Plasma 6 also passes default values as cfg_*Default.
    property string cfg_backendUrlDefault: "http://127.0.0.1:8787"
    property string cfg_deviceIpDefault: ""
    property string cfg_cloudUsernameDefault: ""
    property string cfg_cloudPasswordDefault: ""
    property bool cfg_savePasswordInWidgetDefault: false
    property string cfg_languageDefault: "en"
    property string cfg_currencySymbolDefault: "zł"
    property int cfg_refreshSecondsDefault: 5
    property int cfg_barCountDefault: 4
    property int cfg_liveBarCountDefault: 64
    property string cfg_barColoringDefault: "off"
    property int cfg_maxPowerWDefault: 0
    property bool cfg_chartScaleUsePeakDefault: false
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

    function requestJson(method, path, payload, onOk, onFail, timeoutMs) {
        const xhr = new XMLHttpRequest()
        let finished = false
        xhr.timeout = timeoutMs || 8000
        xhr.ontimeout = function () {
            if (!finished) {
                finished = true
                onFail(History.tr(page.cfg_language, "Timed out waiting for backend"))
            }
        }
        xhr.onreadystatechange = function () {
            if (xhr.readyState !== XMLHttpRequest.DONE || finished) {
                return
            }
            finished = true
            if (xhr.status !== 200) {
                let message = xhr.status === 0
                    ? History.tr(page.cfg_language, "Backend does not respond")
                    : History.tr(page.cfg_language, "Backend error (HTTP %1)", xhr.status)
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
                    onFail(History.tr(page.cfg_language, "Invalid backend response"))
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

    function refreshPeak() {
        requestJson("GET", "/live?n=1", null, function (data) {
            page.peakText = History.isNumber(data.peak_w) && data.peak_w > 0
                ? Math.round(data.peak_w) + " W" : "—"
        }, function () {
            page.peakText = "—"
        })
    }

    function resetPeak() {
        requestJson("POST", "/power-peak/reset", {}, function () {
            page.refreshPeak()
        }, function () {
            page.peakText = "—"
        })
    }

    function fetchBackendConfig() {
        requestJson("GET", "/config", null, function (data) {
            if (!deviceIpField.text && data.ip) {
                deviceIpField.text = data.ip
            }
            if (!deviceIdField.text && data.dev_id && data.dev_id.indexOf("ENTER_YOUR") !== 0) {
                deviceIdField.text = data.dev_id
            }
            if (!cloudUsernameField.text && data.username) {
                cloudUsernameField.text = data.username
            }
        }, function () {
            // the backend may be offline; the fields stay empty
        })
    }

    // Asks the backend to scan the LAN for Tuya plugs (POST /discover) and
    // fills the socket address field with the result. With exactly one plug
    // found it is applied immediately; with several, the user picks one from
    // the combo box below the field.
    function findInNetwork() {
        page.discovering = true
        setBackendStatus(History.tr(page.cfg_language, "Searching the network…"), true)
        requestJson("POST", "/discover", { timeout_seconds: 8 }, function (data) {
            page.discovering = false
            const devices = Array.isArray(data.devices) ? data.devices : []
            page.foundPlugs = devices
            if (devices.length === 0) {
                setBackendStatus(History.tr(page.cfg_language, "No plugs found in the network (is the socket powered and on the same LAN?)"), false)
            } else if (devices.length === 1) {
                deviceIpField.text = devices[0].ip
                setBackendStatus(History.tr(page.cfg_language, "Plug found: %1", devices[0].ip), true)
            } else {
                setBackendStatus(History.tr(page.cfg_language, "Found %1 plug(s) in the network — choose one below.", devices.length), true)
            }
        }, function (message) {
            page.discovering = false
            setBackendStatus(message, false)
        }, 20000)
    }

    function doRestartBackend() {
        requestJson("POST", "/restart", {}, function () {
            setBackendStatus(History.tr(page.cfg_language, "Backend is restarting… wait a few seconds and refresh the widget."), true)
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
        const devId = deviceIdField.text.trim()
        if (devId.length > 0) {
            configPayload.dev_id = devId
        }
        const localKey = localKeyField.text
        if (localKey.length > 0) {
            configPayload.local_key = localKey
        }
        const afterPassword = function () {
            if (!savePasswordCheck.checked) {
                passwordField.text = ""
                page.cfg_cloudPassword = ""
            }
            if (restartCheck.checked) {
                doRestartBackend()
            } else {
                setBackendStatus(History.tr(page.cfg_language, "Saved to the backend. The address and login take effect after a backend restart."), true)
            }
        }
        const afterConfig = function () {
            // The local key now lives only in the backend config file.
            localKeyField.text = ""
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
            setBackendStatus(History.tr(page.cfg_language, "Fill in the socket address, login or password."), false)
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
        languageCombo.currentIndex = page.cfg_language === "pl" ? 1 : 0
        liveBarCountCombo.currentIndex = History.LIVE_BAR_COUNTS.indexOf(History.normalizeLiveBarCount(page.cfg_liveBarCount))
        barColoringCombo.currentIndex = Math.max(0, ["off", "both", "tray", "popup"].indexOf(page.cfg_barColoring))
        History.LANGUAGE = page.cfg_language
        fetchBackendConfig()
        page.settingsReady = true
        page.refreshPeak()
    }

    // Text fields deliberately without Layout.minimumWidth/fillWidth: content wider
    // than the settings window makes the KCM container scroll horizontally to
    // the focused field (the window "slides in from the right" on every click).
    Kirigami.FormLayout {        Kirigami.Separator {
            Kirigami.FormData.label: History.tr(page.cfg_language, "General")
            Kirigami.FormData.isSection: true
        }
        QQC2.ComboBox {
            id: languageCombo

            Kirigami.FormData.label: History.tr(page.cfg_language, "Language:")
            model: ["English", "Polski"]
            onCurrentIndexChanged: {
                if (page.settingsReady) {
                    page.cfg_language = currentIndex === 1 ? "pl" : "en"
                    History.LANGUAGE = page.cfg_language
                }
            }
        }
        Kirigami.Separator {
            Kirigami.FormData.label: History.tr(page.cfg_language, "Plug")
            Kirigami.FormData.isSection: true
        }
        QQC2.TextField {
            id: deviceIpField

            Kirigami.FormData.label: History.tr(page.cfg_language, "Socket address (IP):")
            placeholderText: "e.g. 192.168.0.50"
        }
        RowLayout {
            QQC2.Button {
                text: History.tr(page.cfg_language, "Find in network")
                icon.name: "network-wireless"
                enabled: !page.discovering
                onClicked: page.findInNetwork()
            }
            // Bouncing loader GIF (pure white on transparency). MultiEffect
            // colorization recolors it to the theme text color, so it stays
            // visible on both light and dark color schemes. (A hand-written
            // ShaderEffect would need a precompiled .qsb shader in Qt 6.)
            // The stock BusyIndicator just looks like a cogwheel in Breeze.
            AnimatedImage {
                visible: page.discovering
                playing: visible
                source: "../icons/loader-bounce-96.gif"
                Layout.preferredWidth: Kirigami.Units.iconSizes.small
                Layout.preferredHeight: Kirigami.Units.iconSizes.small
                fillMode: Image.PreserveAspectFit
                smooth: true

                layer.enabled: true
                layer.effect: MultiEffect {
                    colorization: 1.0
                    colorizationColor: Kirigami.Theme.textColor
                }
            }
        }
        QQC2.ComboBox {
            id: foundPlugCombo

            Kirigami.FormData.label: History.tr(page.cfg_language, "Found in the network:")
            visible: page.foundPlugs.length > 1
            model: page.foundPlugs.map(function (device) {
                return device.ip + (device.dev_id ? " (" + device.dev_id + ")" : "")
            })
            onCurrentIndexChanged: {
                if (page.settingsReady && currentIndex >= 0 && currentIndex < page.foundPlugs.length) {
                    deviceIpField.text = page.foundPlugs[currentIndex].ip
                }
            }
        }
        QQC2.TextField {
            id: deviceIdField

            Kirigami.FormData.label: History.tr(page.cfg_language, "Socket device ID:")
            placeholderText: History.tr(page.cfg_language, "from the app / network scan")
        }
        QQC2.TextField {
            id: localKeyField

            Kirigami.FormData.label: History.tr(page.cfg_language, "Socket local key:")
            echoMode: TextInput.Password
            placeholderText: History.tr(page.cfg_language, "leave empty to keep the saved one")
        }
        Kirigami.Separator {
            Kirigami.FormData.label: History.tr(page.cfg_language, "Tuya account")
            Kirigami.FormData.isSection: true
        }
        QQC2.TextField {
            id: cloudUsernameField

            Kirigami.FormData.label: History.tr(page.cfg_language, "Login (e-mail):")
            placeholderText: History.tr(page.cfg_language, "e.g. me@example.com")
        }
        QQC2.TextField {
            id: passwordField

            Kirigami.FormData.label: History.tr(page.cfg_language, "Password:")
            echoMode: TextInput.Password
            onTextChanged: {
                if (page.settingsReady && savePasswordCheck.checked) {
                    page.cfg_cloudPassword = passwordField.text
                }
            }
        }
        QQC2.CheckBox {
            id: savePasswordCheck

            text: History.tr(page.cfg_language, "Also save the password in the widget (not recommended)")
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

        // Plain warning-colored label instead of Kirigami.InlineMessage: inside
        // FormLayout the InlineMessage stretched vertically (its animated
        // implicit-height management fights the layout-assigned height).
        QQC2.Label {
            Layout.maximumWidth: Kirigami.Units.gridUnit * 24
            visible: savePasswordCheck.checked || passwordField.text.length > 0
            color: Kirigami.Theme.neutralTextColor
            wrapMode: Text.WordWrap
            text: History.tr(page.cfg_language, "Warning: the checked password will be saved in the widget configuration as plain text. Any local process and any backup of the user profile will be able to read it. Without the check, the password goes only to the backend KWallet and the field will be cleared.")
        }
        Kirigami.Separator {
            Kirigami.FormData.label: History.tr(page.cfg_language, "Backend")
            Kirigami.FormData.isSection: true
        }
        QQC2.TextField {
            id: backendUrlField

            Kirigami.FormData.label: History.tr(page.cfg_language, "Backend address:")
            placeholderText: "http://127.0.0.1:8787"
        }

        Item {
            Kirigami.FormData.isSection: true
        }
        QQC2.CheckBox {
            id: restartCheck

            checked: true
            text: History.tr(page.cfg_language, "Restart backend after saving")
        }
        RowLayout {
            spacing: Kirigami.Units.smallSpacing

            QQC2.Button {
                text: History.tr(page.cfg_language, "Save to backend")
                icon.name: "document-save"
                onClicked: page.saveToBackend()
            }

            QQC2.Button {
                text: History.tr(page.cfg_language, "Restart backend")
                icon.name: "view-refresh"
                onClicked: page.doRestartBackend()
            }
        }
        QQC2.Label {
            Layout.maximumWidth: Kirigami.Units.gridUnit * 24
            wrapMode: Text.WordWrap
            visible: page.backendStatusText.length > 0
            color: page.backendStatusOk ? Kirigami.Theme.positiveTextColor
                                          : Kirigami.Theme.negativeTextColor
            text: page.backendStatusText
        }
        QQC2.Label {
            Layout.maximumWidth: Kirigami.Units.gridUnit * 24
            wrapMode: Text.WordWrap
            opacity: 0.75
            text: History.tr(page.cfg_language, "Changing the address, login or password in the fields above sends nothing — click “Save to backend”.")
        }
        Kirigami.Separator {
            Kirigami.FormData.label: History.tr(page.cfg_language, "Live chart")
            Kirigami.FormData.isSection: true
        }
        QQC2.SpinBox {
            id: refreshSpin

            Kirigami.FormData.label: History.tr(page.cfg_language, "Reading refresh (s):")
            from: 1
            to: 60
            editable: true
            value: page.cfg_refreshSeconds
            onValueModified: {
                if (page.settingsReady) {
                    page.cfg_refreshSeconds = value
                }
            }
            // NOTE: bare `editText` throws ReferenceError in this handler
            // (seen in the plasmashell journal) - always use the spin id.
            // The explicit cfg write matters too: committing the typed text
            // here must reach cfg_* before Apply reads it.
            onActiveFocusChanged: {
                if (!activeFocus) {
                    value = valueFromText(refreshSpin.editText, locale)
                }
                if (page.settingsReady) {
                    page.cfg_refreshSeconds = value
                }
            }
        }
        QQC2.SpinBox {
            id: barCountSpin

            Kirigami.FormData.label: History.tr(page.cfg_language, "Number of bars in the icon:")
            from: 4
            to: 48
            editable: true
            value: page.cfg_barCount
            onValueModified: {
                if (page.settingsReady) {
                    page.cfg_barCount = value
                }
            }
            // NOTE: bare `editText` throws ReferenceError in this handler
            // (seen in the plasmashell journal) - always use the spin id.
            // The explicit cfg write matters too: committing the typed text
            // here must reach cfg_* before Apply reads it.
            onActiveFocusChanged: {
                if (!activeFocus) {
                    value = valueFromText(barCountSpin.editText, locale)
                }
                if (page.settingsReady) {
                    page.cfg_barCount = value
                }
            }
        }
        QQC2.ComboBox {
            id: liveBarCountCombo

            Kirigami.FormData.label: History.tr(page.cfg_language, "Number of bars in the popup live chart:")
            model: History.LIVE_BAR_COUNTS
            onCurrentIndexChanged: {
                if (page.settingsReady && currentIndex >= 0) {
                    page.cfg_liveBarCount = History.LIVE_BAR_COUNTS[currentIndex]
                }
            }
        }

        RowLayout {
            Kirigami.FormData.label: History.tr(page.cfg_language, "Use highest recorded power as the 100% scale:")
            spacing: Kirigami.Units.smallSpacing

            QQC2.CheckBox {
                id: usePeakCheck

                checked: page.cfg_chartScaleUsePeak
                onToggled: {
                    if (page.settingsReady) {
                        page.cfg_chartScaleUsePeak = checked
                    }
                }
            }

            QQC2.ToolButton {
                icon.name: "view-refresh"
                Accessible.name: History.tr(page.cfg_language, "Reset highest recorded power")
                onClicked: page.resetPeak()
                QQC2.ToolTip.visible: hovered
                QQC2.ToolTip.text: History.tr(page.cfg_language, "Reset highest recorded power")
            }

            QQC2.Label {
                text: History.tr(page.cfg_language, "Highest recorded power:") + " " + page.peakText
            }
        }

        QQC2.SpinBox {
            id: maxPowerSpin
            enabled: !page.cfg_chartScaleUsePeak

            Kirigami.FormData.label: History.tr(page.cfg_language, "Chart 100% scale (watts, 0 = auto):")
            from: 0
            to: 20000
            stepSize: 50
            editable: true
            value: page.cfg_maxPowerW
            onValueModified: {
                if (page.settingsReady) {
                    page.cfg_maxPowerW = value
                }
            }
            // NOTE: bare `editText` throws ReferenceError in this handler
            // (seen in the plasmashell journal) - always use the spin id.
            // The explicit cfg write matters too: committing the typed text
            // here must reach cfg_* before Apply reads it.
            onActiveFocusChanged: {
                if (!activeFocus) {
                    value = valueFromText(maxPowerSpin.editText, locale)
                }
                if (page.settingsReady) {
                    page.cfg_maxPowerW = value
                }
            }
        }

        QQC2.ComboBox {
            id: barColoringCombo

            Kirigami.FormData.label: History.tr(page.cfg_language, "Bar coloring:")
            model: [
                History.tr(page.cfg_language, "Off"),
                History.tr(page.cfg_language, "System tray and popup window"),
                History.tr(page.cfg_language, "System tray only"),
                History.tr(page.cfg_language, "Popup window only")
            ]
            onCurrentIndexChanged: {
                if (page.settingsReady && currentIndex >= 0) {
                    page.cfg_barColoring = ["off", "both", "tray", "popup"][currentIndex]
                }
            }
        }

        Kirigami.Separator {
            Kirigami.FormData.label: History.tr(page.cfg_language, "Costs")
            Kirigami.FormData.isSection: true
        }
        QQC2.SpinBox {
            id: priceSpin

            Kirigami.FormData.label: History.tr(page.cfg_language, "Price per 1 kWh:")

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
            // NOTE: bare `editText` throws ReferenceError in this handler
            // (seen in the plasmashell journal) - always use the spin id.
            // The explicit cfg write matters too: committing the typed text
            // here must reach cfg_* before Apply reads it.
            onActiveFocusChanged: {
                if (!activeFocus) {
                    value = valueFromText(priceSpin.editText, locale)
                }
                if (page.settingsReady) {
                    page.cfg_pricePerKwh = value / page.priceFactor
                }
            }
        }
        QQC2.ComboBox {
            id: currencyField

            Kirigami.FormData.label: History.tr(page.cfg_language, "Currency symbol:")
            // List as in the user's currency screenshot; editable also allows
            // entering a custom symbol from outside the list.
            editable: true
            model: History.CURRENCIES
            onEditTextChanged: {
                if (page.settingsReady) {
                    page.cfg_currencySymbol = currencyField.editText
                }
            }
        }
    }
}
