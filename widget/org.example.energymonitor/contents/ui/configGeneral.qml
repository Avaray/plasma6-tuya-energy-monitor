import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts

import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCMUtils

KCMUtils.SimpleKCM {
    id: page

    // Plasma wypełnia cfg_* wartościami z konfiguracji i odczytuje je po zatwierdzeniu.
    property alias cfg_backendUrl: backendUrlField.text
    property alias cfg_currencySymbol: currencyField.text
    property alias cfg_refreshSeconds: refreshSpin.value
    property alias cfg_barCount: barCountSpin.value
    property alias cfg_maxPowerW: maxPowerSpin.value
    property alias cfg_popupWidth: popupWidthSpin.value
    property alias cfg_popupHeight: popupHeightSpin.value
    property real cfg_pricePerKwh

    // Plasma 6 przekazuje też wartości domyślne jako cfg_*Default.
    property string cfg_backendUrlDefault: "http://127.0.0.1:8787"
    property string cfg_currencySymbolDefault: "zł"
    property int cfg_refreshSecondsDefault: 5
    property int cfg_barCountDefault: 12
    property int cfg_maxPowerWDefault: 0
    property int cfg_popupWidthDefault: 900
    property int cfg_popupHeightDefault: 860
    property real cfg_pricePerKwhDefault: 1.30

    // SpinBox pracuje na liczbach całkowitych, więc cenę przeliczamy przez 10000
    // (cztery miejsca po przecinku).
    readonly property int priceFactor: 10000

    Kirigami.FormLayout {
        QQC2.SpinBox {
            id: priceSpin

            Kirigami.FormData.label: i18n("Cena za 1 kWh:")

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

        QQC2.TextField {
            id: currencyField

            Kirigami.FormData.label: i18n("Symbol waluty:")
            maximumLength: 8
        }

        Item {
            Kirigami.FormData.isSection: true
        }

        QQC2.TextField {
            id: backendUrlField

            Kirigami.FormData.label: i18n("Adres backendu:")
            Layout.minimumWidth: Kirigami.Units.gridUnit * 16
            placeholderText: "http://127.0.0.1:8787"
        }

        QQC2.SpinBox {
            id: refreshSpin

            Kirigami.FormData.label: i18n("Odświeżanie odczytów (s):")
            from: 1
            to: 60
            editable: true
        }

        QQC2.SpinBox {
            id: barCountSpin

            Kirigami.FormData.label: i18n("Liczba słupków w ikonie:")
            from: 4
            to: 48
            editable: true
        }

        QQC2.SpinBox {
            id: maxPowerSpin

            Kirigami.FormData.label: i18n("Skala 100% wykresu (W, 0 = auto):")
            from: 0
            to: 20000
            stepSize: 50
            editable: true
        }

        QQC2.SpinBox {
            id: popupWidthSpin

            Kirigami.FormData.label: i18n("Szerokość okna historii (px):")
            from: 360
            to: 2400
            stepSize: 50
            editable: true
        }

        QQC2.SpinBox {
            id: popupHeightSpin

            Kirigami.FormData.label: i18n("Wysokość okna historii (px):")
            from: 360
            to: 1600
            stepSize: 50
            editable: true
        }
    }
}
