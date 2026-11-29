package com.jerry.freealbum.ui.pair

import android.app.Activity
import android.content.Context
import android.content.Intent
import androidx.activity.result.contract.ActivityResultContract

/**
 * 扫码入口的契约。
 *
 * 为什么不再用库自带的 `ScanContract`
 * ----------------------------------
 * `ScanContract` 启动的是库里的 `CaptureActivity`，而该 Activity 在 aar 的
 * manifest 里硬编码了 `android:screenOrientation="sensorLandscape"`：
 *
 *     <activity android:name="com.journeyapps.barcodescanner.CaptureActivity"
 *               android:screenOrientation="sensorLandscape" ... />
 *
 * 这意味着 `ScanOptions.setOrientationLocked(true)` 只是「锁定当前方向」，
 * 而当前方向由那个 sensorLandscape 决定 —— 结果永远是横屏。
 * 销售单手举机对着电脑屏幕扫，横屏会让取景框只占屏幕中间一条，
 * 二维码得退到半米外才进得去，而且横竖切换还会打断对焦。
 *
 * 所以这里改成启动自己的 [PortraitScanActivity]（manifest 里声明 portrait），
 * 协议也自己定：一个 extra 传提示语进去，一个 extra 把结果带回来。
 * 不依赖库的 Intent 协议，库升级也不会把这条链路改断。
 */
class PortraitScanContract :
    ActivityResultContract<PortraitScanContract.Request, String?>() {

    /** 请求参数。目前只有一句提示语，留成 data class 方便以后加参数。 */
    data class Request(val prompt: String = "")

    override fun createIntent(context: Context, input: Request): Intent =
        Intent(context, PortraitScanActivity::class.java)
            .putExtra(PortraitScanActivity.EXTRA_PROMPT, input.prompt)

    override fun parseResult(resultCode: Int, intent: Intent?): String? =
        if (resultCode == Activity.RESULT_OK) {
            intent?.getStringExtra(PortraitScanActivity.EXTRA_RESULT)
        } else {
            // 用户按了返回键 / 手势返回：null 表示「取消」，不是「失败」。
            // 上层据此区分「扫到了但不是我们的码」与「他不想扫了」。
            null
        }
}
