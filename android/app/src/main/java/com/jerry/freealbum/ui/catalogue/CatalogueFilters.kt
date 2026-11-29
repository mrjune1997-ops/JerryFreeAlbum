package com.jerry.freealbum.ui.catalogue

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.jerry.freealbum.data.catalogue.*
import com.jerry.freealbum.data.db.ParamTagEntity
import com.jerry.freealbum.domain.*

@Composable
fun TagAggregate(albumId: Int, query: String, tags: List<ParamTagEntity>, store: CatalogueStore,
    onQuery: (String)->Unit, onFilter: (TagFilter)->Unit) {
    LazyRow(contentPadding=PaddingValues(horizontal=16.dp),horizontalArrangement=Arrangement.spacedBy(6.dp)) {
        items(minOf(tags.size,10)) {i->val tag=tags[i];AssistChip(onClick={onQuery(tag.name)},label={Text(tag.name)})}
    }
    val tag=CatalogueRules.parseQuery(query,tags).tagFilters.firstOrNull {it.valueNum==null && it.min==null && it.max==null}
        ?.let {f->tags.firstOrNull {it.id==f.tagId}} ?: return
    val values by remember(albumId,tag.id){store.values(albumId,tag.id)}.collectAsState(emptyList())
    val buckets=remember(values,tag) {CatalogueRules.buckets(values.map {it.value to it.count},tag.step,tag.unit)}
    LazyRow(contentPadding=PaddingValues(horizontal=16.dp),horizontalArrangement=Arrangement.spacedBy(6.dp)) {
        items(values.size) {i->val v=values[i];AssistChip(onClick={onFilter(TagFilter(tag.id,valueNum=v.value))},label={Text("${CatalogueRules.num(v.value)}${tag.unit}（${v.count}）")})}
        items(buckets.size) {i->val b=buckets[i];AssistChip(onClick={onFilter(TagFilter(tag.id,min=b.min,max=b.max,exclusiveMax=true))},label={Text("${b.label}（${b.count}）")},enabled=b.count>0)}
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CatalogueFilterSheet(albumId: Int, tags: List<ParamTagEntity>, store: CatalogueStore,
    filters: CatalogueFilters, onChange: (CatalogueFilters)->Unit, count: Int,
    categories: List<String>, category: String?, onCategory: (String?)->Unit, onDismiss: ()->Unit, showPrice: Boolean = true) {
    var expanded by remember {mutableStateOf(false)}
    var selectedTag by remember {mutableStateOf<ParamTagEntity?>(null)}
    ModalBottomSheet(onDismissRequest=onDismiss) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(20.dp),verticalArrangement=Arrangement.spacedBy(8.dp)) {
            Text("筛选产品",style=MaterialTheme.typography.titleLarge)
            Text("分类")
            LazyRow(horizontalArrangement=Arrangement.spacedBy(6.dp)) {
                item{FilterChip(category==null,{onCategory(null)},label={Text("全部")})}
                items(categories.size) {i->FilterChip(category==categories[i],{onCategory(categories[i])},label={Text(categories[i])})}
            }
            Text("参数标签")
            LazyRow(horizontalArrangement=Arrangement.spacedBy(6.dp)) {
                items(if(expanded)tags.size else minOf(10,tags.size)) {i->val t=tags[i];FilterChip(selectedTag?.id==t.id,{selectedTag=t},label={Text(t.name)})}
            }
            if(tags.size>10) TextButton(onClick={expanded=!expanded}) {Text(if(expanded) "收起其余标签" else "展开其余标签")}
            selectedTag?.let {t->
                val values by remember(albumId,t.id){store.values(albumId,t.id)}.collectAsState(emptyList())
                val low=values.firstOrNull()?.value;val high=values.lastOrNull()?.value
                if(low!=null && high!=null && low<high) {
                    val f=filters.tags.firstOrNull {it.tagId==t.id}
                    var range by remember(t.id,f,low,high) {mutableStateOf((f?.min ?: low).toFloat().coerceIn(low.toFloat(),high.toFloat())..(f?.max ?: high).toFloat().coerceIn(low.toFloat(),high.toFloat()))}
                    Text("${t.name} ${CatalogueRules.num(range.start.toDouble())}–${CatalogueRules.num(range.endInclusive.toDouble())}${t.unit} · 命中 $count 款")
                    RangeSlider(range,{range=it},valueRange=low.toFloat()..high.toFloat(),onValueChangeFinished={
                        fun snap(v:Float)=((kotlin.math.round(v/t.step)*t.step).coerceIn(low,high))
                        onChange(filters.copy(tags=filters.tags.filterNot {it.tagId==t.id}+TagFilter(t.id,min=snap(range.start),max=snap(range.endInclusive))))
                    })
                } else if(low!=null) AssistChip(onClick={onChange(filters.copy(tags=filters.tags.filterNot {it.tagId==t.id}+TagFilter(t.id,valueNum=low)))},label={Text("${CatalogueRules.num(low)}${t.unit}")})
                else AssistChip(onClick={onChange(filters.copy(tags=filters.tags.filterNot {it.tagId==t.id}+TagFilter(t.id)))},label={Text("包含 ${t.name}")})
            }
            if (showPrice) {
            Text("价格（画册币种、调整后）")
            var priceMax by remember(filters.price) {mutableStateOf((filters.price?.max ?: 1000.0).toFloat().coerceAtLeast(1f))}
            var prices by remember(filters.price) {mutableStateOf((filters.price?.min ?: 0.0).toFloat()..(filters.price?.max ?: 1000.0).toFloat())}
            Text("${prices.start.toInt()}–${prices.endInclusive.toInt()}")
            RangeSlider(prices,{prices=it},valueRange=0f..maxOf(priceMax,1000f),onValueChangeFinished={onChange(filters.copy(price=PriceFilter(prices.start.toDouble(),prices.endInclusive.toDouble())))})
            LazyRow(horizontalArrangement=Arrangement.spacedBy(6.dp)) {
                listOf(100.0,200.0,500.0,1000.0).forEach {n->item {AssistChip(onClick={onChange(filters.copy(price=PriceFilter(max=n)))},label={Text("${n.toInt()} 以下")})}}
                item {AssistChip(onClick={onChange(filters.copy(price=PriceFilter(min=1000.0)))},label={Text("1000 以上")})}
            }
            Row {Text("含面议",Modifier.weight(1f));Switch(filters.includeNegotiable,{onChange(filters.copy(includeNegotiable=it))})}
            }
            Row {Text("仅有图片",Modifier.weight(1f));Switch(filters.imagesOnly,{onChange(filters.copy(imagesOnly=it))})}
            LazyRow(horizontalArrangement=Arrangement.spacedBy(6.dp)) {
                (if (showPrice) listOf("default" to "默认","price_asc" to "价格升序","price_desc" to "价格降序","updated" to "最近更新") else listOf("default" to "默认", "updated" to "最近更新")).forEach {(id,label)->item{FilterChip(filters.sort==id,{onChange(filters.copy(sort=id))},label={Text(label)})}}
            }
            TextButton(onClick={onChange(CatalogueFilters());onCategory(null)}){Text("清除全部筛选")}
            Button(onClick=onDismiss,modifier=Modifier.fillMaxWidth()){Text("查看 $count 个结果")}
            Spacer(Modifier.height(30.dp))
        }
    }
}
