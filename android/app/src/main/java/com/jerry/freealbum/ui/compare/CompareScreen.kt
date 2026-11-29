package com.jerry.freealbum.ui.compare

import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog

import androidx.compose.foundation.background
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Info
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.LocalTerms
import com.jerry.freealbum.core.LocalLocale
import com.jerry.freealbum.domain.CatalogueRules
import com.jerry.freealbum.ui.common.MessageState
import com.jerry.freealbum.ui.common.ProductThumb
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.isDarkNow
import kotlinx.coroutines.launch

/** One scrollable header controls every data column; labels and header stay visible. */
@Composable
@OptIn(ExperimentalFoundationApi::class)
fun CompareScreen(productIds: List<Int>, onBack: () -> Unit, onOpenProduct: (Int) -> Unit, albumId: Int = 0) {
    val context=LocalContext.current
    val app=context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val strings=LocalStrings.current
    val terms=LocalTerms.current
    val locale=LocalLocale.current
    val vm: CompareViewModel=viewModel(key="compare-"+albumId+"-"+productIds.joinToString("-"),
        factory=CompareViewModel.factory(app.container.repository,productIds,albumId))
    val state by vm.state.collectAsStateWithLifecycle()
    val rate by vm.rate.collectAsStateWithLifecycle()
    val limit by vm.limitReached.collectAsStateWithLifecycle()
    var picker by rememberSaveable {mutableStateOf(false)}
    var query by rememberSaveable {mutableStateOf("")}
    var showRules by rememberSaveable {mutableStateOf(false)}
    var expandedCell by remember {mutableStateOf<Pair<String,String>?>(null)}
    val rtl=LocalLayoutDirection.current==LayoutDirection.Rtl
    val fontScale=LocalDensity.current.fontScale
    val density=LocalDensity.current
    val scope=rememberCoroutineScope()
    val hScroll=rememberScrollState()
    val bodyDrag=rememberDraggableState { delta -> scope.launch {hScroll.scrollBy(-delta)} }
    val labelWidth=100.dp
    val colWidth=140.dp
    val gap=8.dp
    val contentWidth=colWidth*state.products.size + gap*(state.products.size-1).coerceAtLeast(0)
    val winnerColor=if(isDarkNow()) Color(0xFF90CAF9) else Color(0xFF1565C0)
    val selectedIds=state.products.map {it.id}.toSet()
    val candidates=remember(state.candidates,query) {
        val tokens=query.trim().split(Regex("\\s+")).filter {it.isNotBlank()}
        state.candidates.filter { p ->
            val text=p.sku+" "+p.name+" "+p.category
            tokens.all {text.contains(it,ignoreCase=true)}
        }
    }

    if(showRules) AlertDialog(onDismissRequest={showRules=false},title={Text(strings["compare.rules_title"])},
        text={Text(strings["compare.rules"],Modifier.verticalScroll(rememberScrollState()))},
        confirmButton={TextButton(onClick={showRules=false}){Text(strings["albums.got_it"])}})
    expandedCell?.let { cell ->
        AlertDialog(onDismissRequest={expandedCell=null},title={Text(strings["compare.entry"])},
            text={SelectionContainer {Text(cell.first+"\n\n"+cell.second,Modifier.verticalScroll(rememberScrollState()))}},
            confirmButton={TextButton(onClick={expandedCell=null}){Text(strings["compare.done"])}})
    }
    if(picker) AlertDialog(onDismissRequest={picker=false;vm.dismissLimit()},title={Text(strings["compare.pick"])},
        text={Column(Modifier.fillMaxWidth()) {
            val pickerFocus=LocalFocusManager.current
            OutlinedTextField(query,{query=it},modifier=Modifier.fillMaxWidth(),singleLine=true,
                label={Text(strings["compare.search_hint"])},
                trailingIcon={if(query.isNotEmpty()) IconButton(onClick={query=""}) {
                    Icon(Icons.Filled.Close,strings["grid.clear_search"])
                }},
                keyboardOptions=KeyboardOptions(imeAction=ImeAction.Search),
                keyboardActions=KeyboardActions(onSearch={pickerFocus.clearFocus()}))
            Text(strings.format("compare.selected",state.products.size),Modifier.padding(vertical=8.dp))
            if(limit) Text(strings["compare.limit"],color=MaterialTheme.colorScheme.error,
                style=MaterialTheme.typography.bodySmall,modifier=Modifier.padding(bottom=8.dp))
            LazyColumn(Modifier.weight(1f,fill=false).heightIn(max=360.dp)) {
                if(candidates.isEmpty()) item {
                    Text(strings["grid.empty_filtered"],Modifier.padding(vertical=16.dp))
                }
                items(candidates,key={it.id}) {p->
                    Row(Modifier.fillMaxWidth().heightIn(min=56.dp)
                        .toggleable(value=p.id in selectedIds,role=Role.Checkbox,onValueChange={vm.toggle(p.id)})
                        .padding(horizontal=4.dp,vertical=8.dp),verticalAlignment=Alignment.CenterVertically,
                        horizontalArrangement=Arrangement.spacedBy(12.dp)) {
                        Checkbox(checked=p.id in selectedIds,onCheckedChange=null)
                        Box(Modifier.size(48.dp).clip(RoundedCornerShape(8.dp))) {
                            ProductThumb(product=p,imagePath=state.thumbOf(p.id),cacheKey=state.checksumOf(p.id))
                        }
                        Column(Modifier.weight(1f)) {
                            Text(p.sku.ifBlank {p.name},maxLines=2,overflow=TextOverflow.Ellipsis)
                            if(p.sku.isNotBlank()) Text(p.name,style=MaterialTheme.typography.bodySmall,maxLines=2,overflow=TextOverflow.Ellipsis)
                        }
                    }
                }
            }
        }},confirmButton={TextButton(onClick={picker=false;vm.dismissLimit()}){Text(strings["compare.done"])}})

    BoxWithConstraints(Modifier.fillMaxSize().glassBackdrop(isDarkNow()).safeDrawingPadding()) {
    val compact=maxHeight<480.dp || fontScale>1.3f
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(end=8.dp),verticalAlignment=Alignment.CenterVertically) {
            IconButton(onClick=onBack){Icon(Icons.AutoMirrored.Filled.ArrowBack,strings["action.back"])}
            Text(strings.format("compare.title",state.products.size),Modifier.weight(1f),style=MaterialTheme.typography.titleLarge,
                maxLines=1,overflow=TextOverflow.Ellipsis)
            IconButton(onClick={showRules=true}) {Icon(Icons.Filled.Info,strings["compare.rules_title"])}
        }
        TextButton(onClick={picker=true;vm.dismissLimit()},enabled=!state.loading,
            modifier=Modifier.padding(horizontal=12.dp).heightIn(min=48.dp)) {
            Text(strings["compare.pick"]+" · "+strings.format("compare.selected",state.products.size))
        }
        if(state.loading) {
            Box(Modifier.fillMaxSize(),contentAlignment=Alignment.Center){CircularProgressIndicator()}
        } else if(state.products.size<2) {
            MessageState(title=strings["compare.need_two"],detail=strings["compare.short_hint"],
                primaryLabel=strings["compare.pick"],onPrimary={picker=true},modifier=Modifier.fillMaxSize())
        } else {
            // The short-screen header can scroll out of the way of the parameter rows.
            val header: @Composable () -> Unit = {
            Row(Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surface)) {
                Box(Modifier.width(labelWidth).padding(12.dp),contentAlignment=Alignment.BottomStart) {
                    Text(strings["detail.specs"],style=MaterialTheme.typography.labelMedium)
                }
                Row(Modifier.weight(1f).horizontalScroll(hScroll),horizontalArrangement=Arrangement.spacedBy(gap)) {
                    state.products.forEach { p -> key(p.id) {
                        Column(Modifier.width(colWidth).clip(RoundedCornerShape(10.dp))
                            .pointerInput(p.id, rtl) {
                                var distance = 0f
                                val threshold = with(density) { (colWidth / 2).toPx() }
                                detectDragGesturesAfterLongPress(onDragStart = { distance = 0f }, onDrag = { change, delta ->
                                    change.consume()
                                    distance += delta.x * if (rtl) -1 else 1
                                    if (kotlin.math.abs(distance) >= threshold) {
                                        vm.move(p.id, if (distance > 0) 1 else -1)
                                        distance = 0f
                                    }
                                })
                            }
                            .background(MaterialTheme.colorScheme.surfaceVariant).padding(6.dp),horizontalAlignment=Alignment.CenterHorizontally) {
                            Column(Modifier.fillMaxWidth().heightIn(min=48.dp).clip(RoundedCornerShape(8.dp))
                                .clickable(role=Role.Button) {onOpenProduct(p.id)}.padding(4.dp),
                                horizontalAlignment=Alignment.CenterHorizontally) {
                                Box(Modifier.size(if(compact) 48.dp else 72.dp).clip(RoundedCornerShape(8.dp))) {
                                    ProductThumb(product=p,imagePath=state.thumbOf(p.id),cacheKey=state.checksumOf(p.id))
                                }
                                Text(p.sku.ifBlank {p.name},maxLines=2,overflow=TextOverflow.Ellipsis,style=MaterialTheme.typography.labelMedium)
                                if(p.sku.isNotBlank() && !compact) Text(p.name,maxLines=2,overflow=TextOverflow.Ellipsis,style=MaterialTheme.typography.labelSmall)
                            }
                            Spacer(Modifier.height(8.dp))
                            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceEvenly) {
                                TextButton(onClick={vm.move(p.id,-1)}) { Text("←") }
                                TextButton(onClick={vm.move(p.id,1)}) { Text("→") }
                            }
                            OutlinedButton(onClick={vm.toggle(p.id)},modifier=Modifier.fillMaxWidth().heightIn(min=48.dp),
                                contentPadding=PaddingValues(horizontal=8.dp,vertical=8.dp)){Text(strings["compare.remove"])}
                        }
                    } }
                }
            }
            HorizontalDivider()
            }
            val rowDrag=Modifier.draggable(bodyDrag,Orientation.Horizontal,reverseDirection=rtl)
            LazyColumn(Modifier.fillMaxWidth().weight(1f)) {
                if(compact) item(key="products") {header()}
                else stickyHeader(key="products") {header()}
                if (state.album?.showPrice != false) item(key="price") {
                    ComparisonLine(strings["compare.price"],labelWidth,colWidth,gap,contentWidth,hScroll.value,false,
                        state.products.map {CatalogueRules.formatPrice(it,state.album,rate)},emptySet(),winnerColor,rowDrag,
                        onCellClick={i,value ->expandedCell=(strings["compare.price"]+" · "+state.products[i].sku.ifBlank {state.products[i].name}) to value})
                }
                items(state.rows,key={it.key}) { row ->
                    val name=if(locale=="en" && row.nameEn.isNotBlank()) row.nameEn else terms.translate(row.label)
                    ComparisonLine(name+if(row.incompatible) " *" else "",labelWidth,colWidth,gap,contentWidth,hScroll.value,
                        row.different,row.cells,row.winners,winnerColor,rowDrag,
                        onCellClick={i,value ->expandedCell=(name+" · "+state.products[i].sku.ifBlank {state.products[i].name}) to value})
                }
                item {Spacer(Modifier.height(12.dp))}
            }
        }
    }
    }
}

@Composable
private fun ComparisonLine(label: String, labelWidth: androidx.compose.ui.unit.Dp,
    colWidth: androidx.compose.ui.unit.Dp, gap: androidx.compose.ui.unit.Dp, contentWidth: androidx.compose.ui.unit.Dp,
    offset: Int, different: Boolean, cells: List<String>, winners: Set<Int>, winnerColor: Color,
    dragModifier: Modifier,
    onCellClick: (Int,String) -> Unit) {
    Row(dragModifier.fillMaxWidth().height(IntrinsicSize.Min).heightIn(min=76.dp),verticalAlignment=Alignment.CenterVertically) {
        Box(Modifier.width(labelWidth).fillMaxHeight().padding(horizontal=12.dp,vertical=6.dp),contentAlignment=Alignment.CenterStart) {
            Text(label,style=MaterialTheme.typography.labelSmall,maxLines=4,overflow=TextOverflow.Ellipsis,
                color=if(different) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Box(Modifier.weight(1f).fillMaxHeight().clipToBounds()) {
            Row(Modifier.wrapContentWidth(Alignment.Start,unbounded=true).width(contentWidth).offset {IntOffset(-offset,0)}.fillMaxHeight(),horizontalArrangement=Arrangement.spacedBy(gap)) {
                cells.forEachIndexed {index,value ->
                    Box(Modifier.width(colWidth).fillMaxHeight().background(if(index in winners) winnerColor.copy(alpha=.09f) else Color.Transparent)
                        .clickable(role=Role.Button) {onCellClick(index,value)}
                        .padding(6.dp),contentAlignment=Alignment.CenterStart) {
                        Text(value,style=MaterialTheme.typography.labelMedium,maxLines=4,overflow=TextOverflow.Ellipsis,
                            color=if(index in winners) winnerColor else MaterialTheme.colorScheme.onSurface,
                            fontWeight=if(index in winners) FontWeight.Bold else FontWeight.Normal)
                    }
                }
            }
        }
    }
    HorizontalDivider(color=MaterialTheme.colorScheme.outlineVariant.copy(alpha=.4f))
}
