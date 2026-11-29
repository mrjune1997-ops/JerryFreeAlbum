package com.jerry.freealbum.ui.detail

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.PhotoCamera
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.data.repository.ImageSource
import com.jerry.freealbum.data.repository.ImageUploadResult
import com.jerry.freealbum.domain.SquareImage
import com.jerry.freealbum.ui.theme.BrandRed
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * 手机端加图面板。
 *
 * 需求是「直接从手机上传产品图」，并且**成品必须是 1:1**。
 * 所以这里做了三件事：
 *
 * 1. 两个入口（相册 / 拍照）。相册用系统 Photo Picker（`PickVisualMedia`），
 *    它不需要任何存储权限 —— 在 Android 13+ 上申请 READ_MEDIA_IMAGES
 *    会多一次弹窗，而展会现场多一次弹窗就多一次「算了不用了」。
 * 2. 白底 / 黑底选择。非 1:1 的图居中补边，不裁切 ——
 *    裁切会切掉灯体边缘或接线口，客户就看不到完整产品。
 * 3. 说明一行：明确告诉用户「会自动补成正方形」，避免他以为传错了。
 *
 * 处理与入队都在 [com.jerry.freealbum.data.repository.AlbumRepository.queueImageUpload]
 * 里完成，这里只负责拿来源和给反馈。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ImageUploadSheet(
    albumId: Int,
    productId: Int,
    onDismiss: () -> Unit,
    onQueued: (ImageUploadResult.Queued) -> Unit,
    onMessage: (String) -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val repo = app.container.repository
    val strings = LocalStrings.current
    val scope = rememberCoroutineScope()
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)

    var pad by remember { mutableStateOf(SquareImage.PadColor.WHITE) }
    var busy by remember { mutableStateOf(false) }

    /** 相机拍到的临时文件。必须在启动相机前建好并交给 FileProvider。 */
    var pendingCapture by remember { mutableStateOf<File?>(null) }

    fun handle(source: ImageSource) {
        if (busy) return
        busy = true
        scope.launch {
            val result = repo.queueImageUpload(albumId, productId, source, pad)
            busy = false
            when (result) {
                is ImageUploadResult.Queued -> {
                    onQueued(result)
                    onDismiss()
                }
                ImageUploadResult.TooLarge -> onMessage(strings["upload.too_large"])
                ImageUploadResult.DecodeFailed -> onMessage(strings["upload.decode_failed"])
                ImageUploadResult.SaveFailed -> onMessage(strings["upload.save_failed"])
            }
        }
    }

    // ---------- 相册 ----------
    // PickVisualMedia 在 Android 11+ 走系统照片选择器（无权限），
    // 低版本自动降级为 ACTION_GET_CONTENT（同样不需要权限）。
    val pickLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.PickVisualMedia()
    ) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        scope.launch {
            // content:// 必须先复制到应用私有目录：直接读 Uri 在
            // 某些 ROM 上会因权限委托失效而抛 SecurityException，
            // 而且 SquareImage 需要随机访问（先读边界再解码）。
            val tmp = withContext(Dispatchers.IO) {
                runCatching {
                    val f = File(context.cacheDir, "pick-${System.currentTimeMillis()}.jpg")
                    context.contentResolver.openInputStream(uri)?.use { input ->
                        f.outputStream().use { input.copyTo(it) }
                    }
                    f
                }.getOrNull()
            }
            busy = false
            if (tmp == null || !tmp.isFile) {
                onMessage(strings["upload.decode_failed"])
                return@launch
            }
            handle(ImageSource.File(tmp))
            tmp.delete()
        }
    }

    // ---------- 拍照 ----------
    val captureLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.TakePicture()
    ) { ok ->
        val f = pendingCapture
        pendingCapture = null
        if (!ok || f == null || !f.isFile) {
            f?.delete()
            onMessage(strings["upload.capture_failed"])
            return@rememberLauncherForActivityResult
        }
        handle(ImageSource.File(f))
        f.delete()
    }

    fun startCapture() {
        val dir = File(context.cacheDir, "capture").apply { mkdirs() }
        val f = File(dir, "cap-${System.currentTimeMillis()}.jpg")
        pendingCapture = f
        val uri = runCatching {
            FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", f)
        }.getOrNull()
        if (uri == null) {
            onMessage(strings["upload.capture_failed"])
            return
        }
        // 相机应用的权限委托：不加这两行，部分机型会拒绝写目标文件，
        // 表现为「拍完回来图是 0 字节」。
        context.grantUriPermission(
            "com.android.camera", uri,
            android.content.Intent.FLAG_GRANT_WRITE_URI_PERMISSION,
        )
        captureLauncher.launch(uri)
    }

    ModalBottomSheet(
        onDismissRequest = { if (!busy) onDismiss() },
        sheetState = sheetState,
        containerColor = MaterialTheme.colorScheme.surface,
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp)
                .padding(bottom = 26.dp),
        ) {
            Text(
                strings["upload.title"],
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.onSurface,
            )
            Spacer(Modifier.height(4.dp))
            Text(
                strings["upload.square_note"],
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            Spacer(Modifier.height(18.dp))

            // ---------- 补边颜色 ----------
            Text(
                strings["upload.pad_label"],
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurface,
            )
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                PadChip(
                    label = strings["upload.pad_white"],
                    swatch = Color.White,
                    selected = pad == SquareImage.PadColor.WHITE,
                    modifier = Modifier.weight(1f),
                ) { pad = SquareImage.PadColor.WHITE }
                PadChip(
                    label = strings["upload.pad_black"],
                    swatch = Color.Black,
                    selected = pad == SquareImage.PadColor.BLACK,
                    modifier = Modifier.weight(1f),
                ) { pad = SquareImage.PadColor.BLACK }
            }

            Spacer(Modifier.height(20.dp))

            // ---------- 两个来源 ----------
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                SourceButton(
                    icon = Icons.Filled.PhotoLibrary,
                    label = strings["upload.gallery"],
                    enabled = !busy,
                    modifier = Modifier.weight(1f),
                ) {
                    pickLauncher.launch(
                        PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)
                    )
                }
                SourceButton(
                    icon = Icons.Filled.PhotoCamera,
                    label = strings["upload.camera"],
                    enabled = !busy,
                    primary = true,
                    modifier = Modifier.weight(1f),
                ) { startCapture() }
            }

            if (busy) {
                Spacer(Modifier.height(14.dp))
                Text(
                    strings["upload.processing"],
                    style = MaterialTheme.typography.labelMedium,
                    color = BrandRed,
                )
            }
        }
    }
}

@Composable
private fun PadChip(
    label: String,
    swatch: Color,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Row(
        modifier
            .clip(RoundedCornerShape(12.dp))
            .background(
                if (selected) BrandRed.copy(alpha = 0.10f)
                else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.6f)
            )
            .border(
                1.dp,
                if (selected) BrandRed else MaterialTheme.colorScheme.outline.copy(alpha = 0.24f),
                RoundedCornerShape(12.dp),
            )
            .clickable { onClick() }
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // 色块必须带描边：纯白色块在白底卡片上完全看不见。
        Box(
            Modifier
                .size(18.dp)
                .clip(CircleShape)
                .background(swatch)
                .border(0.75.dp, Color.Gray.copy(alpha = 0.5f), CircleShape),
        )
        Spacer(Modifier.width(8.dp))
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            color = if (selected) BrandRed else MaterialTheme.colorScheme.onSurface,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
        )
        if (selected) {
            Spacer(Modifier.weight(1f))
            Icon(Icons.Filled.Check, null, tint = BrandRed, modifier = Modifier.size(15.dp))
        }
    }
}

@Composable
private fun SourceButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    modifier: Modifier = Modifier,
    primary: Boolean = false,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    val bg = if (primary) BrandRed else MaterialTheme.colorScheme.surfaceVariant
    val fg = if (primary) Color.White else MaterialTheme.colorScheme.onSurface
    Row(
        modifier
            .clip(RoundedCornerShape(14.dp))
            .background(if (enabled) bg.copy(alpha = if (primary) 0.94f else 0.72f)
            else bg.copy(alpha = 0.4f))
            .clickable(enabled = enabled) { onClick() }
            .padding(vertical = 14.dp),
        horizontalArrangement = Arrangement.Center,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = fg, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(7.dp))
        Text(
            label,
            style = MaterialTheme.typography.labelLarge,
            color = fg,
            fontWeight = FontWeight.Medium,
        )
    }
}
