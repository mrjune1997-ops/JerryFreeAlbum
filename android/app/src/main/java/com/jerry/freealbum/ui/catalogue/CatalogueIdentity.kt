package com.jerry.freealbum.ui.catalogue

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import com.jerry.freealbum.data.db.CatalogueMetadataEntity
import kotlinx.serialization.json.*
import java.io.File

@Composable
fun CatalogueIdentity(data: CatalogueMetadataEntity) {
    val strings=com.jerry.freealbum.core.LocalStrings.current
    var expanded by remember(data.albumId) {mutableStateOf(false)}
    Row(horizontalArrangement=Arrangement.spacedBy(10.dp)) {
        listOf(data.coverPath to strings["catalogue.cover"],data.logoPath to strings["catalogue.logo"],data.customerLogoPath to strings["catalogue.customer_logo"]).forEach { (path,label) ->
            if(path.isNotBlank()) Column {
                AsyncImage(File(path),label,Modifier.size(68.dp),contentScale=ContentScale.Fit)
                Text(label,style=MaterialTheme.typography.labelSmall)
            }
        }
    }
    if(data.missingAssets>0) Text(strings.format("catalogue.missing_assets",data.missingAssets),color=MaterialTheme.colorScheme.error)
    if(data.albumJson!="{}" || data.settingsJson!="{}") {
        TextButton(onClick={expanded=!expanded}) {Text(strings["catalogue.info"])}
        if(expanded) {
            listOf(data.albumJson,data.settingsJson).forEach { raw ->
                val obj=remember(raw){runCatching {Json.parseToJsonElement(raw) as? JsonObject}.getOrNull()}
                obj?.forEach { (key,value) ->
                    Text(key+"："+((value as? JsonPrimitive)?.contentOrNull ?: value.toString()),style=MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}
