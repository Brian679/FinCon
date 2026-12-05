package zw.gov.chipingerdc.shared

import kotlinx.coroutines.flow.MutableStateFlow

/** A screen to open when the app is started from outside it – e.g. "notification:<id>" from a tapped phone notification. */
object LaunchTarget {
    val pending = MutableStateFlow<String?>(null)
}
