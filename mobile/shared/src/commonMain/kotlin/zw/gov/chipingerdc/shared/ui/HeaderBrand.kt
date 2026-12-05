package zw.gov.chipingerdc.shared.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.jetbrains.compose.resources.painterResource
import zw.gov.chipingerdc.shared.resources.Res
import zw.gov.chipingerdc.shared.resources.council_logo

/**
 * Header brand: the council logo, then the council name in gold on one line.
 * The font grows on wide screens and shrinks on small phones so the name always fits – never wrapped or cut.
 * On wide screens the council app adds "Administration" after the name.
 */
@Composable
fun HeaderBrand(modifier: Modifier = Modifier, logoSize: Dp = 36.dp) {
    val name = LocalSiteName.current
    val suffix = LocalSiteSuffix.current
    // desktops: the menu panel on the left already shows the logo and name – the page beside it shows no second copy
    if (name.isBlank()) { Spacer(modifier); return }
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        Image(painterResource(Res.drawable.council_logo), contentDescription = "Council logo",
            modifier = Modifier.height(logoSize).clip(RoundedCornerShape(4.dp)).background(Color.White).padding(2.dp))
        Spacer(Modifier.width(10.dp))
        BoxWithConstraints(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
            val maxSize = if (maxWidth >= 600.dp) 24f else 20f      // a bit bigger on tablets and desktops
            val text = if (suffix.isNotBlank() && maxWidth >= 520.dp) "$name – $suffix" else name
            val measurer = rememberTextMeasurer()
            val style = TextStyle(fontWeight = FontWeight.Light, fontSize = maxSize.sp)
            val fullWidthPx = measurer.measure(text, style, maxLines = 1, softWrap = false).size.width
            val availPx = with(LocalDensity.current) { maxWidth.toPx() }
            // Scale down just enough to fit (with a small margin); the size is fixed in sp but the layout is in px.
            val size = if (fullWidthPx <= availPx) maxSize else maxOf(9f, maxSize * availPx / fullWidthPx * 0.97f)
            Text(text, color = CrdcColors.Gold, style = style.copy(fontSize = size.sp), maxLines = 1, softWrap = false)
        }
    }
}
