package zw.gov.chipingerdc.shared.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

const val NO_INTERNET = "No internet connection."

/** Wi-Fi symbol with a line through it (no extra icon library needed). */
@Composable
fun WifiOffIcon(color: Color, size: Dp = 22.dp, modifier: Modifier = Modifier) {
    Canvas(modifier.size(size)) {
        val w = this.size.width
        val stroke = w * 0.09f
        val dot = Offset(w / 2f, w * 0.80f)
        // three arcs centred on the dot, opening upwards
        for (r in listOf(0.22f, 0.42f, 0.62f)) {
            val radius = w * r
            drawArc(
                color = color, startAngle = 225f, sweepAngle = 90f, useCenter = false,
                topLeft = Offset(dot.x - radius, dot.y - radius), size = Size(radius * 2, radius * 2),
                style = Stroke(width = stroke, cap = StrokeCap.Round),
            )
        }
        drawCircle(color, radius = stroke * 0.9f, center = dot)
        // the "off" line
        drawLine(color, Offset(w * 0.12f, w * 0.10f), Offset(w * 0.88f, w * 0.92f), strokeWidth = stroke, cap = StrokeCap.Round)
    }
}

/** Red message box with the Wi-Fi-off icon: "No internet connection." */
@Composable
fun NoInternetMessage(modifier: Modifier = Modifier) {
    Row(
        modifier.fillMaxWidth().background(CrdcColors.MsgError).padding(horizontal = 10.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        WifiOffIcon(CrdcColors.Danger, 20.dp, Modifier.padding(end = 8.dp))
        Text(NO_INTERNET, color = CrdcColors.Body, fontSize = 13.sp)
    }
}

/**
 * What to tell the user when a request fails: the server's own message (e.g. "Not enough funds"),
 * or simply "No internet connection." – never technical details or the server address.
 */
fun userError(e: Throwable): String = when (e) {
    is zw.gov.chipingerdc.shared.api.ApiException, is zw.gov.chipingerdc.shared.api.AuthExpiredException -> e.message ?: NO_INTERNET
    else -> NO_INTERNET
}

