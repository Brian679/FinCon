package zw.gov.chipingerdc.shared.ui

import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.ui.layout.layoutId
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import zw.gov.chipingerdc.shared.sync.SyncState

private val Square = RoundedCornerShape(0.dp)
private val Radius4 = RoundedCornerShape(4.dp)

/** Draws a 1dp hairline along the bottom edge (Django admin table rows). */
fun Modifier.bottomRule(color: Color = CrdcColors.Hairline, width: Dp = 1.dp) = drawBehind {
    val y = size.height - width.toPx() / 2
    drawLine(color, Offset(0f, y), Offset(size.width, y), width.toPx())
}

/**
 * Screen frame in the Django-admin layout:
 *  header (site name in gold, user links) · breadcrumbs bar (with sync status) · page title · content.
 */
/** Height of the green header bar (below the status bar) and of the breadcrumb bar – the same on every screen and panel. */
val HEADER_HEIGHT = 56.dp
val CRUMBS_HEIGHT = 36.dp

@Composable
fun AppScreen(
    title: String,
    onBack: (() -> Unit)? = null,
    sync: SyncState? = null,
    pending: Long = 0,
    onSync: (() -> Unit)? = null,
    actions: @Composable () -> Unit = {},
    content: @Composable ColumnScope.() -> Unit,
) {
    Column(Modifier.fillMaxSize().background(Color.White)) {
        // #header
        // Fixed heights so every header lines up – the menu panel beside (or over) a screen has its gold rule and
        // breadcrumb bar at exactly the same height as the screen, whether or not it shows the menu icon / profile picture.
        Row(
            Modifier.fillMaxWidth().background(CrdcColors.Green).statusBarsPadding().height(HEADER_HEIGHT).padding(start = 16.dp, end = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            LocalMenuOpener.current?.let { open ->
                // menu icon (three bars): opens the department menu
                Column(Modifier.clickable { open() }.padding(end = 14.dp, top = 4.dp, bottom = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    repeat(3) { Box(Modifier.width(22.dp).height(2.dp).background(Color.White)) }
                }
            }
            HeaderBrand(Modifier.weight(1f), logoSize = 34.dp)
            actions()
            LocalProfile.current?.let { ProfileButton(it) }
        }
        Box(Modifier.fillMaxWidth().height(3.dp).background(CrdcColors.Gold))
        // div.breadcrumbs
        Row(
            Modifier.fillMaxWidth().background(CrdcColors.GreenDark).height(CRUMBS_HEIGHT).padding(horizontal = 16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(if (onBack != null) "‹ Back" else "Home", color = Color.White, fontSize = 13.sp,
                modifier = if (onBack != null) Modifier.clickable { onBack() } else Modifier)
            if (onBack != null) {
                Text("  ›  $title", color = CrdcColors.BreadcrumbsText, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f))
            } else Spacer(Modifier.weight(1f))
            if (sync != null) SyncStatus(sync, pending, onSync)
        }
        // Responsive body: full width on phones, a centred column of at most MAX_CONTENT_WIDTH on tablets and desktops.
        BoxWithConstraints(Modifier.fillMaxSize()) {
            CompositionLocalProvider(LocalWidthClass provides widthClass(maxWidth)) {
                Column(Modifier.align(Alignment.TopCenter).widthIn(max = MAX_CONTENT_WIDTH).fillMaxWidth().fillMaxHeight()) {
                    if (sync?.needsLogin == true) {
                        Message("Your session has expired. Please log in again.", MessageKind.WARNING, Modifier.padding(start = 12.dp, end = 12.dp, top = 10.dp))
                    }
                    // ul.messagelist: the "… was added successfully." note shown on the screen a save returns to
                    Flash.text?.takeIf { Flash.forTitle == title || Flash.forTitle == "*" }?.let { note ->
                        Message(note, MessageKind.SUCCESS, Modifier.padding(start = 12.dp, end = 12.dp, top = 10.dp))
                        DisposableEffect(note) { onDispose { if (Flash.text == note) Flash.text = null } }
                    }
                    // h1 (light, quiet) with the screen's object-tools on the right, as in the admin
                    val tools = remember { TitleTools() }
                    BoxWithConstraints(Modifier.fillMaxWidth().padding(start = 16.dp, end = 12.dp, top = 12.dp, bottom = 6.dp)) {
                        val toolsMax = maxWidth * 0.62f
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(title, fontSize = 20.sp, fontWeight = FontWeight.Light, color = CrdcColors.Muted,
                                modifier = Modifier.weight(1f).padding(end = 8.dp), maxLines = 2, overflow = TextOverflow.Ellipsis)
                            if (tools.items.isNotEmpty()) Box(Modifier.widthIn(max = toolsMax)) {
                                ObjectTools(Modifier.wrapContentWidth()) { tools.items.forEach { (_, c) -> c.value() } }
                            }
                        }
                    }
                    CompositionLocalProvider(LocalTitleTools provides tools) {
                        Column(Modifier.fillMaxSize(), content = content)
                    }
                }
            }
        }
    }
}

/** Screen width classes (as in Material window size classes): phones, large phones / small tablets, tablets & desktops. */
enum class WidthClass { COMPACT, MEDIUM, EXPANDED }

fun widthClass(width: Dp): WidthClass = when {
    width < 600.dp -> WidthClass.COMPACT
    width < 900.dp -> WidthClass.MEDIUM
    else -> WidthClass.EXPANDED
}

/** The width class of the screen area the current screen is drawn in. */
val LocalWidthClass = compositionLocalOf { WidthClass.COMPACT }

/** Widest a screen's content gets – wider windows show it centred (like the website's content column). */
val MAX_CONTENT_WIDTH = 1040.dp

/**
 * Tiles (figures, shortcuts) laid out in as many columns as fit: 2 on a phone, 3 on a large phone in landscape or a small
 * tablet, up to [maxColumns] on tablets and desktops. Each cell gets the Modifier to size it.
 */
@Composable
fun AdaptiveGrid(cells: List<@Composable (Modifier) -> Unit>, minCellWidth: Dp = 160.dp, maxColumns: Int = 4, spacing: Dp = 8.dp) {
    if (cells.isEmpty()) return
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val fit = ((maxWidth + spacing) / (minCellWidth + spacing)).toInt()
        val cols = fit.coerceIn(1, maxColumns).coerceAtMost(cells.size).coerceAtLeast(if (maxWidth >= 260.dp && cells.size > 1) 2 else 1)
        Column(verticalArrangement = Arrangement.spacedBy(spacing)) {
            cells.chunked(cols).forEach { row ->
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(spacing)) {
                    row.forEach { it(Modifier.weight(1f)) }
                    repeat(cols - row.size) { Spacer(Modifier.weight(1f)) }
                }
            }
        }
    }
}

/** Width of a slide-in menu: never more than 85 % of the screen (small phones), never more than 320 dp. */
fun drawerWidth(screenWidth: Dp): Dp = minOf(320.dp, screenWidth * 0.85f)

@Composable
private fun SyncStatus(state: SyncState, pending: Long, onSync: (() -> Unit)?) {
    val text = when {
        state.running -> "Syncing…"
        pending > 0 -> "$pending waiting · Sync"
        state.lastSync != null -> "Synced ${prettyDate(state.lastSync).takeLast(5)}"
        else -> "Sync"
    }
    Text(text, color = if (state.online == false || pending > 0) CrdcColors.Gold else CrdcColors.BreadcrumbsText, fontSize = 12.sp,
        modifier = if (onSync != null && !state.running) Modifier.clickable { onSync() } else Modifier)
}

/** Kept for callers that show sync status on their own. */
@Composable
fun SyncBar(state: SyncState, pending: Long, onSync: (() -> Unit)?) = SyncStatus(state, pending, onSync)

@Composable
fun ScrollColumn(content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp), content = content)
}

@Composable
fun ListScreen(content: LazyListScope.() -> Unit) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp), content = content)
}

/** div.module with an <h2>/<caption> bar. */
@Composable
fun SectionCard(title: String? = null, modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Column(modifier.fillMaxWidth().border(1.dp, CrdcColors.Hairline, Square).background(Color.White)) {
        if (title != null) Caption(title)
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp), content = content)
    }
}

@Composable
fun Caption(title: String, color: Color = CrdcColors.Green) {
    Text(title.uppercase(), color = Color.White, fontSize = 12.sp, letterSpacing = 0.5.sp,
        modifier = Modifier.fillMaxWidth().background(color).padding(horizontal = 8.dp, vertical = 8.dp))
}

/** One row of a Django admin results table. Tap opens it; a long press pops up its [actions] (edit, delete, …). */
@Composable
fun RowCard(
    title: String,
    subtitle: String? = null,
    trailing: String? = null,
    status: String? = null,
    statusCode: String? = null,
    note: String? = null,
    actions: List<ItemAction> = emptyList(),
    onClick: (() -> Unit)? = null,
) {
    LongPressItem(actions, onClick) { selected ->
        Row(
            Modifier.fillMaxWidth().background(if (selected) CrdcColors.Selected else Color.White)
                .bottomRule().padding(horizontal = 8.dp, vertical = 10.dp),
            verticalAlignment = Alignment.Top,
        ) {
            Column(Modifier.weight(1f)) {
                Text(title, color = if (onClick != null) CrdcColors.Blue else CrdcColors.Body, fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                if (!subtitle.isNullOrBlank()) Text(subtitle, fontSize = 12.sp, color = CrdcColors.Muted, maxLines = 3, overflow = TextOverflow.Ellipsis,
                    lineHeight = 16.sp)
                if (!note.isNullOrBlank()) Text(note, fontSize = 12.sp, color = if (note.startsWith("Not saved")) CrdcColors.Danger else CrdcColors.Warning)
            }
            Column(horizontalAlignment = Alignment.End, modifier = Modifier.padding(start = 8.dp)) {
                if (trailing != null) Text(trailing, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = CrdcColors.Body)
                if (status != null) StatusChip(status, statusCode ?: status)
            }
        }
    }
}

/**
 * Something a user can do to an item, offered when it is long-pressed (or as a pill on its record screen). [confirm] names the item and asks first;
 * [onReason] asks for a reason as well and passes it on; [shareText] makes it a "Share" item.
 */
data class ItemAction(val label: String, val danger: Boolean = false, val confirm: String? = null,
                      val onReason: ((String) -> Unit)? = null, val shareText: String? = null, val onClick: () -> Unit = {})

/** "Delete" for a long-press menu: asks "Delete [what]?" and the reason, then [onDelete] with that reason. */
fun deleteAction(what: String, onDelete: (reason: String) -> Unit) = ItemAction("Delete", danger = true, confirm = what, onReason = onDelete)

/** "Remove" for things that need no reason (e.g. a notification). */
fun removeAction(what: String, onRemove: () -> Unit) = ItemAction("Remove", danger = true, confirm = what, onClick = onRemove)

/** "Share" for a long-press menu: the record's reference and details, through the phone's share sheet. */
fun shareAction(text: String) = ItemAction("Share", shareText = text)

/**
 * A list item, as a row of the admin's results table: a tap opens it; a long press pops its [actions] up beside it
 * (no menu icon). The item stays highlighted while its options are showing. With no actions it is a plain tap target.
 */
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
fun LongPressItem(actions: List<ItemAction>, onClick: (() -> Unit)?, modifier: Modifier = Modifier, content: @Composable (selected: Boolean) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val haptic = androidx.compose.ui.platform.LocalHapticFeedback.current
    val press = when {
        actions.isEmpty() && onClick == null -> Modifier
        actions.isEmpty() -> Modifier.clickable { onClick?.invoke() }
        else -> Modifier.combinedClickable(
            onClick = { onClick?.invoke() },
            onLongClick = {
                haptic.performHapticFeedback(androidx.compose.ui.hapticfeedback.HapticFeedbackType.LongPress)
                menu = true
            },
        )
    }
    Box(modifier.fillMaxWidth().then(press)) {
        content(menu)
        if (actions.isNotEmpty()) Box(Modifier.align(Alignment.BottomStart).padding(start = 24.dp)) {
            ActionsMenu(actions, menu, onDismiss = { menu = false }, onDone = {})
        }
    }
}

/**
 * The admin's object-tools: grey pills at the top of a record screen (Edit, Print, Share …). A danger action
 * (Delete, Withdraw) is a red pill at the end. Shows nothing when there are none.
 */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun MoreActions(actions: List<ItemAction>, modifier: Modifier = Modifier, inTitle: Boolean = true) {
    if (actions.isEmpty()) return
    var asking by remember { mutableStateOf<ItemAction?>(null) }
    val share = zw.gov.chipingerdc.shared.rememberShareText()
    val pills: @Composable () -> Unit = {
        actions.forEach { a ->
            AdminButton(a.label, {
                when {
                    a.shareText != null -> share(a.shareText)
                    a.confirm != null -> asking = a
                    else -> a.onClick()
                }
            }, if (a.danger || isOpposing(a.label)) CrdcColors.Danger else CrdcColors.ActionLight, true, false, Modifier)
        }
    }
    // A record's tools sit on the title line, at the top right (admin object-tools).
    if (inTitle && LocalTitleTools.current != null) TopAction { pills() }
    else androidx.compose.foundation.layout.FlowRow(
        modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 4.dp, bottom = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.End),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) { pills() }
    asking?.let { a ->
        val withReason = a.onReason
        if (withReason != null) ReasonDialog("${a.label} ${a.confirm}?", a.label, onConfirm = { r -> withReason(r) }) { asking = null }
        else ConfirmDialog("${a.label} ${a.confirm}?", "Do you want to continue?", a.label, onConfirm = { a.onClick() }) { asking = null }
    }
}

@Composable
private fun ActionsMenu(actions: List<ItemAction>, expanded: Boolean, onDismiss: () -> Unit, onDone: () -> Unit) {
    var asking by remember { mutableStateOf<ItemAction?>(null) }
    val share = zw.gov.chipingerdc.shared.rememberShareText()
    DropdownMenu(expanded, onDismiss, containerColor = Color.White) {
        actions.forEachIndexed { i, a ->
            if (a.danger && i > 0) HorizontalDivider(color = CrdcColors.Hairline)
            DropdownMenuItem(
                text = { Text(a.label, fontSize = 15.sp, color = if (a.danger) CrdcColors.Danger else CrdcColors.Body) },
                onClick = {
                    onDismiss()
                    when {
                        a.shareText != null -> { onDone(); share(a.shareText) }
                        a.confirm != null -> asking = a
                        else -> { onDone(); a.onClick() }
                    }
                },
            )
        }
    }
    asking?.let { a ->
        val withReason = a.onReason
        if (withReason != null) ReasonDialog("${a.label} ${a.confirm}?", a.label, onConfirm = { r -> onDone(); withReason(r) }) { asking = null }
        else ConfirmDialog("${a.label} ${a.confirm}?", "Do you want to continue?", a.label, onConfirm = { onDone(); a.onClick() }) { asking = null }
    }
}

private enum class Tone { GOOD, BAD, ATTENTION, NEUTRAL }

private fun tone(code: String): Tone = when (code.uppercase()) {
    "VALID", "PAID", "ISSUED", "APPROVED", "AUTHORISED", "VERIFIED", "RESOLVED", "CLOSED", "COMPLETED", "DONE", "ALLOCATED", "ACTIVE",
    "ORDERED", "INSPECTED", "RESPONDED", "GOOD" -> Tone.GOOD
    "VOIDED", "REJECTED", "FAILED", "CANCELLED", "EXPIRED", "URGENT", "CRITICAL", "QUERIED", "BROKEN", "RETURNED", "FINE" -> Tone.BAD
    "LOCAL", "SECONDARY", "SKIPPED", "WAITING" -> Tone.NEUTRAL
    else -> Tone.ATTENTION
}

fun statusColor(code: String): Color = when (tone(code)) {
    Tone.GOOD -> CrdcColors.Success
    Tone.BAD -> CrdcColors.Danger
    Tone.ATTENTION -> CrdcColors.Warning
    Tone.NEUTRAL -> CrdcColors.Muted
}

/** Status text with Django admin's yes / no / alert icon. */
@Composable
fun StatusChip(text: String, code: String = text) {
    // "Awaiting payment" (e.g. a licence) still needs something from the client: never show it as done
    val t = if (text.contains("awaiting", ignoreCase = true) || text.contains("unpaid", ignoreCase = true) ||
        (text.startsWith("pending", ignoreCase = true) && !text.contains("payment", ignoreCase = true))) Tone.ATTENTION else tone(code)
    val icon = when (t) { Tone.GOOD -> "✔ "; Tone.BAD -> "✖ "; Tone.ATTENTION -> "⚠ "; Tone.NEUTRAL -> "" }
    val color = when (t) { Tone.GOOD -> CrdcColors.Success; Tone.BAD -> CrdcColors.Danger; Tone.ATTENTION -> CrdcColors.Warning; Tone.NEUTRAL -> CrdcColors.Muted }
    Text(icon + text, color = color, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
}

@Composable
fun KeyValue(label: String, value: String?) {
    Row(Modifier.fillMaxWidth().bottomRule().padding(vertical = 6.dp)) {
        Text("$label:", color = CrdcColors.Medium, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.width(if (LocalWidthClass.current == WidthClass.COMPACT) 120.dp else 170.dp))
        Text(value?.ifBlank { "—" } ?: "—", fontSize = 13.sp, color = CrdcColors.Body, modifier = Modifier.weight(1f))
    }
}

/** Flat summary box (top rule in the council colour). */
@Composable
fun Kpi(label: String, value: String, sub: String? = null, color: Color = CrdcColors.Green, modifier: Modifier = Modifier, onClick: (() -> Unit)? = null) {
    val rule = when (color) { CrdcColors.Warning -> CrdcColors.Gold; else -> color }
    Column(
        modifier.border(1.dp, CrdcColors.Hairline, Square).background(Color.White)
            .then(if (onClick != null) Modifier.clickable { onClick() } else Modifier),
    ) {
        Box(Modifier.fillMaxWidth().height(3.dp).background(rule))
        Column(Modifier.padding(horizontal = 10.dp, vertical = 8.dp)) {
            Text(label.uppercase(), fontSize = 10.sp, letterSpacing = 0.3.sp, color = CrdcColors.Muted, maxLines = 2, lineHeight = 13.sp)
            Text(value, fontSize = if (value.length > 7) 16.sp else 21.sp, maxLines = 1, softWrap = false, color = if (color == CrdcColors.Danger) CrdcColors.Danger else CrdcColors.Body)
            if (sub != null) Text(sub, fontSize = 11.sp, color = CrdcColors.Muted, maxLines = 1)
        }
    }
}

/** Django admin form row: bold label, bordered input. */
/** Inside a filter panel or a row of inputs, fields keep the label above the box. */
val LocalStackedFields = compositionLocalOf { false }

/**
 * A Django admin form-row: the label in a 160dp column on the left with the input beside it (on a wide screen),
 * the label above the input on a phone or wherever the row is narrow; help and errors under the input; a hairline
 * under the row. Rows passed a [modifier] (side by side in a Row) stay stacked and unruled.
 */
@Composable
fun FormRow(label: String, modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    val standalone = modifier == Modifier && !LocalStackedFields.current
    val labelText = @Composable { m: Modifier ->
        Text("$label:", fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = CrdcColors.Medium, modifier = m)
    }
    if (!standalone) {
        Column(modifier.fillMaxWidth()) {
            labelText(Modifier.padding(bottom = 4.dp))
            Column(verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
        }
        return
    }
    BoxWithConstraints(Modifier.fillMaxWidth().bottomRule().padding(top = 2.dp, bottom = 10.dp)) {
        if (maxWidth >= 520.dp) Row(Modifier.fillMaxWidth()) {
            labelText(Modifier.width(170.dp).padding(top = 10.dp, end = 10.dp))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
        } else Column(Modifier.fillMaxWidth()) {
            labelText(Modifier.padding(bottom = 4.dp))
            Column(verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
        }
    }
}

/** Help text under an input (admin .help). */
@Composable
fun HelpText(text: String, error: Boolean = false) =
    Text(text, fontSize = 12.sp, color = if (error) CrdcColors.Danger else CrdcColors.Muted)

private val INPUT_MAX = 460.dp
/** A button set beside an input rather than in a submit row of its own. */
private val INLINE = Modifier.heightIn(min = 35.dp)
private val TEXTAREA_MAX = 680.dp

@Composable
private fun TextInput(value: String, onChange: (String) -> Unit, number: Boolean, password: Boolean, singleLine: Boolean, minLines: Int, error: Boolean) {
    val single = singleLine && minLines == 1
    BasicTextField(
        value = value,
        onValueChange = onChange,
        singleLine = single,
        minLines = minLines,
        textStyle = TextStyle(fontSize = 15.sp, color = CrdcColors.Body),
        visualTransformation = if (password) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = when {
            password -> KeyboardType.Password
            number -> KeyboardType.Decimal
            else -> KeyboardType.Text
        }),
        modifier = Modifier.widthIn(max = if (single) INPUT_MAX else TEXTAREA_MAX).fillMaxWidth(),
        decorationBox = { inner ->
            Box(Modifier.fillMaxWidth().heightIn(min = 40.dp).border(1.dp, if (error) CrdcColors.Danger else CrdcColors.Border, Radius4)
                .background(Color.White, Radius4).padding(horizontal = 8.dp, vertical = 9.dp)) { inner() }
        },
    )
}

@Composable
fun Field(
    label: String,
    value: String,
    onChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    number: Boolean = false,
    password: Boolean = false,
    singleLine: Boolean = true,
    minLines: Int = 1,
    error: String? = null,
    help: String? = null,
) {
    FormRow(label, modifier) {
        if (error != null) HelpText(error, error = true)
        TextInput(value, onChange, number, password, singleLine, minLines, error != null)
        if (help != null) HelpText(help)
    }
}

/** Select box. */
@Composable
fun <T> Picker(label: String, options: List<T>, selected: T?, toLabel: (T) -> String, onSelect: (T) -> Unit, modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    FormRow(label, modifier) {
        Box(Modifier.widthIn(max = INPUT_MAX).fillMaxWidth()) {
            Row(
                Modifier.fillMaxWidth().heightIn(min = 40.dp).border(1.dp, CrdcColors.Border, Radius4).background(Color.White, Radius4)
                    .clickable { open = true }.padding(horizontal = 8.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(selected?.let(toLabel) ?: "---------", fontSize = 15.sp, color = CrdcColors.Body, modifier = Modifier.weight(1f),
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text("▾", color = CrdcColors.Muted)
            }
            DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                options.forEach { opt -> DropdownMenuItem(text = { Text(toLabel(opt)) }, onClick = { onSelect(opt); open = false }) }
            }
        }
    }
}

@Composable
fun ChoicePicker(label: String, choices: List<Pair<String, String>>, selected: String, onSelect: (String) -> Unit) =
    Picker(label, choices, choices.firstOrNull { it.first == selected }, { it.second }, { onSelect(it.first) })

/**
 * Buttons follow Django admin (base.css / forms.css): 4dp corners, 15×10 padding, 13sp text, sized to the label.
 * Every action is blue; an action that opposes, cancels or removes something is red ([isOpposing]).
 * PrimaryButton is the form's main action – the admin's dark-blue, upper-case SAVE in a grey submit row.
 */
private val OPPOSING = Regex("^(no[, ]|delete|reject|decline|cancel|suspend|revoke|return|refuse|void|write[ -]?off|remove|deactivate|disqualify|" +
    "terminate|block|withdraw|dismiss|not approved|disapprove|stop|unlink|fail)", RegexOption.IGNORE_CASE)

fun isOpposing(label: String) = OPPOSING.containsMatchIn(label.trim())

/** True inside a [SubmitRow]: buttons there are drawn bare (the row is the grey bar). */
val LocalInSubmitRow = compositionLocalOf { false }

@Composable
fun PrimaryButton(text: String, onClick: () -> Unit, enabled: Boolean = true, busy: Boolean = false, color: Color = CrdcColors.Green) {
    val red = color == CrdcColors.Danger || isOpposing(text)
    if (LocalObjectTools.current) return ToolPill(text, onClick, if (red) CrdcColors.Danger else CrdcColors.ActionLight)
    val bg = if (red) CrdcColors.Danger else CrdcColors.Action
    val label = if (red) text else text.uppercase()
    if (LocalInSubmitRow.current) AdminButton(label, onClick, bg, enabled && !busy, busy, Modifier)
    else SubmitRow { AdminButton(label, onClick, bg, enabled && !busy, busy, Modifier) }
}

@Composable
fun SecondaryButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val red = isOpposing(text)
    val bg = if (red) CrdcColors.Danger else CrdcColors.ActionLight
    when {
        LocalObjectTools.current -> ToolPill(text, onClick, bg)
        LocalInSubmitRow.current || modifier != Modifier -> AdminButton(text, onClick, bg, true, false, modifier)
        else -> SubmitRow { AdminButton(text, onClick, bg, true, false, Modifier) }   // a button on its own sits in a submit row
    }
}

@Composable
fun AdminButton(text: String, onClick: () -> Unit, bg: Color, enabled: Boolean, busy: Boolean, modifier: Modifier) {
    val atEnd = LocalInSubmitRow.current && bg == CrdcColors.Danger
    Box(
        modifier.then(if (atEnd) Modifier.layoutId(SUBMIT_END) else Modifier).heightIn(min = 35.dp).background(if (enabled) bg else bg.copy(alpha = 0.4f), Radius4)
            .then(if (enabled) Modifier.clickable { onClick() } else Modifier).padding(horizontal = 15.dp, vertical = 10.dp),
        contentAlignment = Alignment.Center,
    ) {
        if (busy) CircularProgressIndicator(Modifier.width(16.dp).height(16.dp), color = Color.White, strokeWidth = 2.dp)
        else Text(text, color = Color.White, fontSize = 13.sp, lineHeight = 15.sp)
    }
}

enum class MessageKind { SUCCESS, WARNING, ERROR, INFO }

/** ul.messagelist li */
@Composable
fun Message(text: String, kind: MessageKind, modifier: Modifier = Modifier) {
    if (text == NO_INTERNET) { NoInternetMessage(modifier); return }
    val (bg, icon, iconColor) = when (kind) {
        MessageKind.SUCCESS -> Triple(CrdcColors.MsgSuccess, "✔", CrdcColors.Success)
        MessageKind.WARNING -> Triple(CrdcColors.MsgWarning, "⚠", CrdcColors.Warning)
        MessageKind.ERROR -> Triple(CrdcColors.MsgError, "✖", CrdcColors.Danger)
        MessageKind.INFO -> Triple(CrdcColors.MsgInfo, "ℹ", CrdcColors.Blue)
    }
    Row(modifier.fillMaxWidth().background(bg).padding(horizontal = 10.dp, vertical = 9.dp)) {
        Text(icon, color = iconColor, fontSize = 13.sp, modifier = Modifier.padding(end = 8.dp))
        Text(text, color = CrdcColors.Body, fontSize = 13.sp)
    }
}

@Composable
fun InfoBox(text: String, color: Color = CrdcColors.Blue) = Message(text, when {
    text.startsWith("Not saved") -> MessageKind.ERROR   // a change the server refused (see SyncEngine)
    else -> when (color) {
    CrdcColors.Danger -> MessageKind.ERROR
    CrdcColors.Warning, CrdcColors.Gold -> MessageKind.WARNING
    CrdcColors.Success, CrdcColors.Green -> MessageKind.SUCCESS
    else -> MessageKind.INFO
} })

@Composable
fun Empty(text: String) {
    Text(text, color = CrdcColors.Muted, fontSize = 13.sp, modifier = Modifier.fillMaxWidth().bottomRule().padding(8.dp))
}

@Composable
fun Progress(percent: Int) {
    LinearProgressIndicator(progress = { percent.coerceIn(0, 100) / 100f }, modifier = Modifier.fillMaxWidth().height(6.dp),
        color = CrdcColors.Green, trackColor = CrdcColors.Hairline)
}

@Composable
fun Divider() = HorizontalDivider(Modifier.padding(vertical = 4.dp), color = CrdcColors.Hairline)

@Composable
fun Gap(h: Int = 8) = Spacer(Modifier.height(h.dp))

@Composable
fun ConfirmDialog(title: String, text: String, confirm: String = "Confirm", onConfirm: () -> Unit, onDismiss: () -> Unit) {
    val danger = confirm.startsWith("Delete") || confirm.startsWith("Remove")
    AlertDialog(
        onDismissRequest = onDismiss,
        shape = Radius4,
        containerColor = Color.White,
        title = { Text(title, fontSize = 18.sp, color = CrdcColors.Body) },
        text = { Text(text, fontSize = 14.sp, color = CrdcColors.Muted) },
        confirmButton = {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                AdminButton(if (danger || isOpposing(confirm)) "Yes, ${confirm.lowercase()}" else confirm, { onConfirm(); onDismiss() }, CrdcColors.Action, true, false, Modifier)
                AdminButton("No, take me back", onDismiss, CrdcColors.Danger, true, false, Modifier)
            }
        },
    )
}

/** Asks for the reason before a delete; [confirm] stays disabled until one is typed. */
@Composable
fun ReasonDialog(title: String, confirm: String = "Delete", onConfirm: (String) -> Unit, onDismiss: () -> Unit) {
    var reason by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        shape = Radius4,
        containerColor = Color.White,
        title = { Text(title, fontSize = 18.sp, color = CrdcColors.Body) },
        text = { Field("Reason", reason, { reason = it }, singleLine = false, minLines = 2) },
        confirmButton = {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                AdminButton("Yes, ${confirm.lowercase()}", { onConfirm(reason.trim()); onDismiss() }, CrdcColors.Action, reason.isNotBlank(), false, Modifier)
                AdminButton("No, take me back", onDismiss, CrdcColors.Danger, true, false, Modifier)
            }
        },
    )
}

/** Approve / reject panel (submit-row with a default and a delete-style button). */
@Composable
fun DecisionPanel(title: String, approveText: String = "Approve", rejectText: String = "Reject", onDecide: (approve: Boolean, comment: String) -> Unit) {
    var comment by remember { mutableStateOf("") }
    SectionCard(title) {
        Field("Comment", comment, { comment = it }, singleLine = false, minLines = 2)
        SubmitRow {
            AdminButton(approveText.uppercase(), { onDecide(true, comment) }, CrdcColors.Action, true, false, Modifier)
            AdminButton(rejectText, { onDecide(false, comment) }, CrdcColors.Danger, true, false, Modifier)
        }
    }
}

/** div.submit-row */
@Composable
fun SubmitRow(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalInSubmitRow provides true) {
        androidx.compose.ui.layout.Layout(
            content = content,
            modifier = modifier.fillMaxWidth().padding(vertical = 6.dp).background(CrdcColors.Darkened, Radius4)
                .border(1.dp, CrdcColors.Hairline, Radius4).padding(horizontal = 14.dp, vertical = 12.dp),
        ) { measurables, constraints ->
            // Main actions flow from the left; red ones (Delete, Reject, Cancel …) sit together at the right-hand end,
            // as the admin's "Delete" does. Buttons wrap onto a new line when the screen is narrow.
            val gap = 10.dp.roundToPx()
            val width = constraints.maxWidth
            val loose = constraints.copy(minWidth = 0, minHeight = 0)
            val items = measurables.map { (it.layoutId == SUBMIT_END) to it.measure(loose) }
            val lines = mutableListOf<MutableList<androidx.compose.ui.layout.Placeable>>(mutableListOf())
            var x = 0
            items.filter { !it.first }.forEach { (_, p) ->
                if (x > 0 && x + p.width > width) { lines.add(mutableListOf()); x = 0 }
                lines.last().add(p); x += p.width + gap
            }
            val ends = items.filter { it.first }.map { it.second }
            val endWidth = ends.sumOf { it.width } + gap * (ends.size - 1).coerceAtLeast(0)
            val lastUsed = if (lines.last().isEmpty()) 0 else lines.last().sumOf { it.width } + gap * lines.last().size
            val endOnNewLine = ends.isNotEmpty() && lines.last().isNotEmpty() && lastUsed + endWidth > width
            val lineHeights = lines.map { l -> l.maxOfOrNull { it.height } ?: 0 }.toMutableList()
            val endHeight = ends.maxOfOrNull { it.height } ?: 0
            if (endOnNewLine) lineHeights.add(endHeight) else if (ends.isNotEmpty()) lineHeights[lineHeights.lastIndex] = maxOf(lineHeights.last(), endHeight)
            val heights = lineHeights.filter { it > 0 }
            val total = heights.sum() + gap * (heights.size - 1).coerceAtLeast(0)
            layout(width, total.coerceAtLeast(0)) {
                var y = 0
                lines.forEachIndexed { i, l ->
                    if (l.isEmpty()) return@forEachIndexed
                    var px = 0
                    l.forEach { p -> p.place(px, y + (lineHeights[i] - p.height) / 2); px += p.width + gap }
                    if (i < lines.lastIndex || endOnNewLine) y += lineHeights[i] + gap
                }
                var ex = width - endWidth
                val rowH = if (endOnNewLine) endHeight else lineHeights.last()
                ends.forEach { p -> p.place(ex.coerceAtLeast(0), y + (rowH - p.height) / 2); ex += p.width + gap }
            }
        }
    }
}

/** layoutId of a button that belongs at the right-hand end of a submit row. */
const val SUBMIT_END = "submit-row-end"

/** Django admin index: a module whose rows are links with optional count and "+ Add" link. */
data class IndexRow(val label: String, val count: Int = 0, val onOpen: () -> Unit, val onAdd: (() -> Unit)? = null, val heading: Boolean = false)

@Composable
fun IndexModule(title: String, rows: List<IndexRow>, expanded: Boolean = true, onToggle: (() -> Unit)? = null) {
    Column(Modifier.fillMaxWidth().border(1.dp, CrdcColors.Hairline, Square)) {
        if (onToggle == null) Caption(title) else Row(
            Modifier.fillMaxWidth().background(CrdcColors.Green).clickable { onToggle() }.padding(horizontal = 8.dp, vertical = 11.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(title.uppercase(), color = Color.White, fontSize = 12.sp, letterSpacing = 0.5.sp, modifier = Modifier.weight(1f))
            Text(if (expanded) "▾" else "▸", color = Color.White, fontSize = 14.sp)
        }
        if (expanded) rows.forEachIndexed { i, r ->
            if (r.heading) {
                Text(r.label.uppercase(), color = CrdcColors.Muted, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.4.sp,
                    modifier = Modifier.fillMaxWidth().background(CrdcColors.Darkened).bottomRule().padding(horizontal = 10.dp, vertical = 6.dp))
            } else Row(
                Modifier.fillMaxWidth().background(if (i % 2 == 1) CrdcColors.Darkened else Color.White).bottomRule()
                    .padding(horizontal = 10.dp, vertical = 11.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(r.label + if (r.count > 0) " (${r.count})" else "", color = CrdcColors.Blue, fontSize = 15.sp,
                    modifier = Modifier.weight(1f).clickable { r.onOpen() })
                if (r.onAdd != null) Row(Modifier.clickable { r.onAdd.invoke() }, verticalAlignment = Alignment.CenterVertically) {
                    Text("✚ ", color = Color(0xFF70BF2B), fontSize = 13.sp); Text("Add", color = CrdcColors.Blue, fontSize = 13.sp)
                }
            }
        }
    }
}

/** When set (phones), the header shows a menu icon that calls it. */
val LocalMenuOpener = androidx.compose.runtime.staticCompositionLocalOf<(() -> Unit)?> { null }

/** Simple back-stack navigator shared by both apps. */
class Navigator<S>(start: S) {
    private val stack = androidx.compose.runtime.mutableStateListOf(start)
    val current: S get() = stack.last()
    val canGoBack: Boolean get() = stack.size > 1
    fun push(screen: S) { stack.add(screen) }
    fun pop() { if (stack.size > 1) stack.removeAt(stack.lastIndex) }
    fun replaceAll(screen: S) { stack.clear(); stack.add(screen) }
}

/** One input in an [ActionPanel]. kind: text, number, multiline, choice. */
data class FieldSpec(val key: String, val label: String, val kind: String = "text", val choices: List<Pair<String, String>> = emptyList(), val initial: String = "")

private val NEGATIVE_ACTIONS = setOf("reject", "return", "fail", "cancel")

/** A small form with stage buttons (recommend / approve / reject …) in a submit row. */
@Composable
fun ActionPanel(title: String, fields: List<FieldSpec>, buttons: List<Pair<String, String>>, note: String? = null,
                onAction: (action: String, values: Map<String, String>) -> Unit) {
    val values = remember(title) { mutableStateMapOf<String, String>().apply { fields.forEach { put(it.key, it.initial.ifBlank { it.choices.firstOrNull()?.first ?: "" }) } } }
    // choices that load after the panel first shows (e.g. the business centres) still get a selected value
    fields.forEach { f ->
        if (f.kind == "choice" && f.choices.isNotEmpty() && f.choices.none { it.first == values[f.key] })
            values[f.key] = f.initial.takeIf { i -> f.choices.any { it.first == i } } ?: f.choices.first().first
    }
    SectionCard(title) {
        fields.forEach { f ->
            when (f.kind) {
                "choice" -> ChoicePicker(f.label, f.choices, values[f.key] ?: "") { values[f.key] = it }
                "multiline" -> Field(f.label, values[f.key] ?: "", { values[f.key] = it }, singleLine = false, minLines = 3)
                "number" -> Field(f.label, values[f.key] ?: "", { values[f.key] = it }, number = true)
                else -> Field(f.label, values[f.key] ?: "", { values[f.key] = it })
            }
        }
        SubmitRow {
            buttons.forEachIndexed { i, (action, label) ->
                val bg = when {
                    action in NEGATIVE_ACTIONS || isOpposing(label) -> CrdcColors.Danger
                    i == 0 -> CrdcColors.Action
                    else -> CrdcColors.ActionLight
                }
                AdminButton(if (bg == CrdcColors.Action) label.uppercase() else label, { onAction(action, values.toMap()) }, bg, true, false, Modifier)
            }
        }
        if (note != null) Text(note, fontSize = 11.sp, color = CrdcColors.Muted)
    }
}

/** The admin's inline "✚ Add another …" link, below a list of lines on a form. */
@Composable
fun AddAnotherLink(text: String, onClick: () -> Unit) {
    Row(Modifier.clickable { onClick() }.padding(vertical = 10.dp, horizontal = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("✚ ", color = Color(0xFF70BF2B), fontSize = 13.sp); Text(text, color = CrdcColors.Blue, fontSize = 13.sp)
    }
}

/** The admin's inline delete mark: a small red ✕ with the word Remove, at the top right of a line. */
@Composable
fun RemoveLink(onClick: () -> Unit, text: String = "Remove") {
    Row(Modifier.clickable { onClick() }.padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("✕ ", color = CrdcColors.Danger, fontSize = 13.sp); Text(text, color = CrdcColors.Danger, fontSize = 13.sp)
    }
}

/** True inside [ObjectTools]: buttons there are drawn as the admin's object-tools pills. */
val LocalObjectTools = compositionLocalOf { false }

/**
 * The admin's object-tools: the screen's own links ("+ Add …", "Edit", "Open the letter") as small grey pills on the
 * right, above the content (blue; red for an opposing action). Any PrimaryButton / SecondaryButton inside is drawn as a pill.
 */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun ObjectTools(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalObjectTools provides true) {
        androidx.compose.foundation.layout.FlowRow(modifier.fillMaxWidth().padding(vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.End), verticalArrangement = Arrangement.spacedBy(6.dp)) { content() }
    }
}

@Composable
private fun ToolPill(text: String, onClick: () -> Unit, bg: Color = CrdcColors.ActionLight) {
    AdminButton(text, onClick, bg, true, false, Modifier)
}

/** The pills shown beside the screen's title (filled by [TopAction] calls inside the screen). */
class TitleTools {
    val items = androidx.compose.runtime.mutableStateListOf<Pair<Any, androidx.compose.runtime.State<@Composable () -> Unit>>>()
}

val LocalTitleTools = compositionLocalOf<TitleTools?> { null }

/**
 * The screen's own links ("+ Add …", "Edit", "Print", "Change password") as admin object-tools pills on the title line,
 * at the top right – wherever in the screen this is called.
 */
@Composable
fun TopAction(content: @Composable () -> Unit) {
    val host = LocalTitleTools.current
    if (host == null) {
        Box(Modifier.fillMaxWidth().padding(horizontal = 12.dp)) { ObjectTools { content() } }
        return
    }
    val latest = androidx.compose.runtime.rememberUpdatedState(content)
    val key = remember { Any() }
    androidx.compose.runtime.DisposableEffect(host) {
        host.items.add(key to latest)
        onDispose { host.items.removeAll { it.first === key } }
    }
}


/** Search box shown above every list. */
@Composable
fun ListSearch(value: String, modifier: Modifier = Modifier, label: String = "Search", onChange: (String) -> Unit) {
    Field(label, value, onChange, modifier.padding(bottom = 6.dp))
}

/** Items whose text contains the search words (every word must appear). */
fun <T> List<T>.matching(q: String): List<T> {
    val words = q.trim().lowercase().split(" ").filter { it.isNotBlank() }
    if (words.isEmpty()) return this
    return filter { item -> val text = item.toString().lowercase(); words.all { it in text } }
}


/** "lat, lng" text → (latitude, longitude), or null. */
fun parseGps(text: String): Pair<Double, Double>? {
    val parts = text.trim().split(Regex("[,;\\s]+")).filter { it.isNotBlank() }
    if (parts.size != 2) return null
    val lat = parts[0].toDoubleOrNull() ?: return null
    val lng = parts[1].toDoubleOrNull() ?: return null
    return if (lat in -90.0..90.0 && lng in -180.0..180.0) lat to lng else null
}

/** Opens the place in Google Maps (the Google Maps app on a phone, the browser elsewhere). */
fun googleMapsLink(gps: String): String? = parseGps(gps)?.let { (lat, lng) -> "https://www.google.com/maps/search/?api=1&query=$lat,$lng" }

/** A GPS position field: typed, or taken from the device ("Use current location"), with a link to Google Maps. */
@Composable
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
fun GpsField(label: String, value: String, onChange: (String) -> Unit) {
    var note by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    val locate = zw.gov.chipingerdc.shared.rememberLocationRequest { fix, error ->
        busy = false
        if (fix != null) {
            onChange(fix.text)
            note = fix.accuracyMetres?.let { "Accurate to about ${it.toInt()} m" }
        } else note = error
    }
    FormRow(label) {
        if (value.isNotBlank() && parseGps(value) == null) HelpText("Enter latitude, longitude, e.g. -20.188300, 32.623600", error = true)
        TextInput(value, onChange, false, false, true, 1, value.isNotBlank() && parseGps(value) == null)
        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            SecondaryButton(if (busy) "Finding your position…" else "Use current location", { busy = true; note = null; locate() }, INLINE)
            googleMapsLink(value)?.let { link -> SecondaryButton("View on Google Maps", { uri.openUri(link) }, INLINE) }
        }
        note?.let { HelpText(it) }
    }
}

/** GPS points along a line (a road): one "lat, lng" per line; each tap adds the device's current position as the next point. */
@Composable
fun RouteField(label: String, value: String, onChange: (String) -> Unit) {
    var note by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val current by androidx.compose.runtime.rememberUpdatedState(value)
    val locate = zw.gov.chipingerdc.shared.rememberLocationRequest { fix, error ->
        busy = false
        if (fix != null) {
            onChange(current.trimEnd().let { if (it.isBlank()) fix.text else it + "\n" + fix.text })
            note = fix.accuracyMetres?.let { "Last point accurate to about ${it.toInt()} m" }
        } else note = error
    }
    val lines = value.lines().filter { it.isNotBlank() }
    val bad = lines.any { parseGps(it) == null }
    FormRow(label) {
        if (bad) HelpText("Each line must be latitude, longitude, e.g. -20.188300, 32.623600", error = true)
        TextInput(value, onChange, false, false, false, 3, bad)
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            SecondaryButton(if (busy) "Finding your position…" else "Add my current location", { busy = true; note = null; locate() }, INLINE)
            HelpText(listOfNotNull("${lines.count { parseGps(it) != null }} route point" + if (lines.count { parseGps(it) != null } == 1) "" else "s", note).joinToString(" · "))
        }
    }
}

/** A road drawn as a line: start, route points and end, opened as a route in Google Maps. */
@Composable
fun RouteRow(start: String, route: String, end: String, lengthKm: String = "") {
    val pts = (listOf(start) + route.lines() + listOf(end)).mapNotNull { parseGps(it) }
    if (pts.size < 2) { if (pts.size == 1) LocationRow(start.ifBlank { end }); return }
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    fun f(p: Pair<Double, Double>) = "${p.first},${p.second}"
    val mid = pts.drop(1).dropLast(1).take(9)
    val link = "https://www.google.com/maps/dir/?api=1&origin=${f(pts.first())}&destination=${f(pts.last())}" +
        if (mid.isEmpty()) "" else "&waypoints=" + mid.joinToString("%7C") { f(it) }
    KeyValue("Start GPS", start)
    KeyValue("End GPS", end)
    KeyValue("Route", "${pts.size} GPS points" + if (lengthKm.isNotBlank()) " · $lengthKm km" else "")
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        SecondaryButton("Open the route in Google Maps", { uri.openUri(link) })
        SecondaryButton("Directions to the start", { uri.openUri("https://www.google.com/maps/dir/?api=1&destination=${f(pts.first())}") })
    }
}

/** A located record's position, with buttons to open it in Google Maps or get directions. */
@Composable
fun LocationRow(gps: String) {
    val p = parseGps(gps) ?: return
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    KeyValue("GPS position", gps)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        SecondaryButton("Open in Google Maps", { uri.openUri("https://www.google.com/maps/search/?api=1&query=${p.first},${p.second}") })
        SecondaryButton("Directions", { uri.openUri("https://www.google.com/maps/dir/?api=1&destination=${p.first},${p.second}") })
    }
}


/**
 * Search box with a filter (funnel) button beside it. The filters themselves show under the box only while the
 * button is on; [active] is how many filters are set (shown on the button, so a filtered list is never a surprise).
 */
@Composable
fun SearchWithFilter(label: String, value: String, onChange: (String) -> Unit, active: Int, open: Boolean, onToggle: () -> Unit,
                     onClear: (() -> Unit)? = null, filters: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Box(Modifier.weight(1f)) { Field(label, value, onChange, Modifier.fillMaxWidth()) }
            FilterButton(active, open, onToggle)
        }
        if (open) Column(Modifier.fillMaxWidth().padding(top = 8.dp).border(1.dp, CrdcColors.Hairline).background(CrdcColors.Darkened).padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            CompositionLocalProvider(LocalStackedFields provides true) { filters() }
            if (onClear != null && active > 0) Text("Clear filters", color = CrdcColors.Blue, fontSize = 13.sp, modifier = Modifier.clickable { onClear() })
        }
    }
}

@Composable
private fun FilterButton(active: Int, open: Boolean, onClick: () -> Unit) {
    val on = open || active > 0
    Box(Modifier.width(46.dp).height(42.dp).border(1.dp, if (on) CrdcColors.Action else CrdcColors.Border, Radius4)
        .background(if (open) CrdcColors.Action else Color.White, Radius4).clickable { onClick() }, contentAlignment = Alignment.Center) {
        val c = if (open) Color.White else if (active > 0) CrdcColors.Action else CrdcColors.Medium
        androidx.compose.foundation.Canvas(Modifier.width(18.dp).height(18.dp)) {
            val w = size.width; val h = size.height
            val funnel = androidx.compose.ui.graphics.Path().apply {
                moveTo(0f, 0f); lineTo(w, 0f); lineTo(w * 0.62f, h * 0.48f); lineTo(w * 0.62f, h); lineTo(w * 0.38f, h * 0.82f)
                lineTo(w * 0.38f, h * 0.48f); close()
            }
            drawPath(funnel, c)
        }
        if (active > 0) Box(Modifier.align(Alignment.TopEnd).padding(2.dp).width(15.dp).height(15.dp).background(CrdcColors.Danger, RoundedCornerShape(8.dp)),
            contentAlignment = Alignment.Center) { Text(active.toString(), color = Color.White, fontSize = 9.sp) }
    }
}

/** Opens links through the system, but never lets a missing browser / dialler crash the screen. */
@Composable
fun SafeLinks(content: @Composable () -> Unit) {
    val base = androidx.compose.ui.platform.LocalUriHandler.current
    val safe = remember(base) {
        object : androidx.compose.ui.platform.UriHandler {
            override fun openUri(uri: String) { runCatching { base.openUri(uri) } }
        }
    }
    CompositionLocalProvider(androidx.compose.ui.platform.LocalUriHandler provides safe, content = content)
}

/** A one-off success note for the screen titled [forTitle] ("*": whichever screen shows next) – the admin's message after a save. */
object Flash {
    var text by mutableStateOf<String?>(null)
    var forTitle: String = ""
    fun show(text: String, onScreen: String) { forTitle = onScreen; this.text = text }
}
