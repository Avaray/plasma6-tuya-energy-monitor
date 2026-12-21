import QtQuick

import org.kde.plasma.plasmoid
import org.kde.plasma.configuration

ConfigModel {
    ConfigCategory {
        name: i18n("Ogólne")
        icon: "configure"
        source: "configGeneral.qml"
    }
}
