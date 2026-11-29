package com.jerry.freealbum.ui.common

import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.*
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.*
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil.compose.AsyncImage
import coil.imageLoader
import coil.request.ImageRequest
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.File

@Composable
fun FullScreenGallery(paths: List<String>, title: String, initial: Int = 0, onDismiss: () -> Unit) {
    if(paths.isEmpty()) return
    val context=LocalContext.current;val scope=rememberCoroutineScope()
    val density=LocalDensity.current
    var index by remember(paths) { mutableIntStateOf(initial.coerceIn(paths.indices)) }
    var scale by remember(index) { mutableFloatStateOf(1f) }
    var offset by remember(index) { mutableStateOf(Offset.Zero) }
    var controls by remember {mutableStateOf(true)}
    var activity by remember {mutableLongStateOf(0)}
    var lastTap by remember {mutableLongStateOf(0)}
    var tapJob by remember {mutableStateOf<Job?>(null)}
    LaunchedEffect(activity,index) {controls=true;delay(3000);controls=false}
    DisposableEffect(Unit) {onDispose {tapJob?.cancel()}}
    val screenWidth=LocalConfiguration.current.screenWidthDp
    val decodeWidth=with(density) {(screenWidth.dp*2).roundToPx()}
    LaunchedEffect(paths,index,decodeWidth) {
        val jobs=listOf(index-1,index+1).filter {it in paths.indices}.map {i->
            context.imageLoader.enqueue(ImageRequest.Builder(context).data(File(paths[i])).size(decodeWidth).build())
        }
        try {kotlinx.coroutines.awaitCancellation()} finally {jobs.forEach {it.dispose()}}
    }
    Dialog(onDismissRequest=onDismiss,properties=DialogProperties(usePlatformDefaultWidth=false,decorFitsSystemWindows=false)) {
        BoxWithConstraints(Modifier.fillMaxSize().background(Color.Black)) {
            val width=constraints.maxWidth.toFloat();val height=constraints.maxHeight.toFloat()
            val exitDistance=with(density){120.dp.toPx()}
            AsyncImage(
                model=ImageRequest.Builder(context).data(File(paths[index])).size(decodeWidth).crossfade(200).build(),
                contentDescription="$title ${index+1}/${paths.size}",contentScale=ContentScale.Fit,
                modifier=Modifier.fillMaxSize().graphicsLayer {scaleX=scale;scaleY=scale;translationX=offset.x;translationY=offset.y}
                    .pointerInput(paths,index,width,height) {
                        awaitEachGesture {
                            val down=awaitFirstDown(requireUnconsumed=false)
                            tapJob?.cancel()
                            var movement=Offset.Zero;var multi=false;var moved=false;var edge=0f
                            do {
                                val event=awaitPointerEvent()
                                val pan=event.calculatePan();val zoom=event.calculateZoom()
                                if(event.changes.count {it.pressed}>1) {
                                    multi=true;scale=(scale*zoom).coerceIn(1f,4f)
                                }
                                movement+=pan
                                if(movement.getDistance()>viewConfiguration.touchSlop) moved=true
                                if(scale>1f) {
                                    val x=(width*(scale-1))/2;val y=(height*(scale-1))/2
                                    val desired=offset+pan
                                    offset=Offset(desired.x.coerceIn(-x,x),desired.y.coerceIn(-y,y))
                                    edge+=desired.x-offset.x
                                } else offset=Offset.Zero
                                event.changes.forEach {it.consume()}
                                activity++
                            } while(event.changes.any {it.pressed})
                            if(!multi && moved) {
                                tapJob?.cancel()
                                val swipe=if(scale>1f) edge else movement.x
                                if(kotlin.math.abs(swipe)>width*.25f) {
                                    index=(index+if(swipe<0) 1 else -1).coerceIn(paths.indices)
                                    scale=1f;offset=Offset.Zero
                                } else if(scale==1f && movement.y>exitDistance && movement.y>kotlin.math.abs(movement.x)) onDismiss()
                            } else if(!multi) {
                                val now=down.uptimeMillis
                                if(now-lastTap<300) {tapJob?.cancel();scale=if(scale>1f) 1f else 2f;offset=Offset.Zero;lastTap=0}
                                else {
                                    lastTap=now;tapJob?.cancel()
                                    tapJob=scope.launch {delay(300);if(scale>1f){scale=1f;offset=Offset.Zero}else onDismiss()}
                                }
                            }
                        }
                    },
            )
            androidx.compose.animation.AnimatedVisibility(controls,Modifier.align(Alignment.TopCenter)) {
                Row(Modifier.fillMaxWidth().statusBarsPadding().background(Color.Black.copy(alpha=.6f)).padding(12.dp),verticalAlignment=Alignment.CenterVertically) {
                    Text("$title · ${index+1}/${paths.size}",Modifier.weight(1f),color=Color.White,maxLines=2)
                    IconButton(onClick=onDismiss){Icon(Icons.Default.Close,"关闭",tint=Color.White)}
                }
            }
        }
    }
}
