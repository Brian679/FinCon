package zw.gov.chipingerdc.shared

import kotlinx.coroutines.flow.MutableStateFlow

/** A screen to open when the app is started from outside it – e.g. "notification:<id>" from a tapped phone notification. */
object LaunchTarget {
    val pending = MutableStateFlow<String?>(null)
}

/** Whether the phone may show the council's notifications in its notification panel, and how to switch them on. */
object PhoneAlerts {
    val enabled = MutableStateFlow(true)
    var turnOn: () -> Unit = {}
}
