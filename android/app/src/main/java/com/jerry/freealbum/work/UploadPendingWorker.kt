package com.jerry.freealbum.work

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.jerry.freealbum.FreeAlbumApp
import com.jerry.freealbum.core.Logs

/**
 * 回传待提交队列。
 *
 * 文档 §7.3 明确「**不做**后台常驻轮询：手机端不是监控系统，
 * 定时任务耗电且没有收益，用打开时检查就够了」。
 * 所以这里**不是**周期任务，而是「一次性 + WiFi 约束」：
 *
 * 用户拍了纠错样本后入队一次，WorkManager 把它挂起，
 * 直到设备连上**不计费网络（WiFi）且电量不低**才真正执行。
 * 这正是文档要求的「连上 PC 所在 WiFi 时自动上传」，
 * 而且不需要自己写 NetworkCallback + 前台服务。
 *
 * 执行完成后任务自然结束，不会留在后台轮询。
 */
class UploadPendingWorker(
    context: Context,
    params: WorkerParameters,
) : CoroutineWorker(context, params) {

    override suspend fun doWork(): Result {
        val app = applicationContext as? FreeAlbumApp ?: return Result.success()
        val repo = app.container.repository

        // 未配对时本地队列无处可传，直接结束。
        // 返回 success 而非 retry：配对是个需要用户操作的前置条件，
        // 反复重试只会耗电。
        if (!repo.isPaired) return Result.success()

        return try {
            val ok = repo.uploadPending()
            repo.purgeFinishedActions()
            if (ok) Result.success() else Result.retry()
        } catch (e: Exception) {
            Logs.e("后台上传失败", e)
            Result.retry()
        }
    }

    companion object {
        private const val NAME = "upload-pending"

        /**
         * 入队一次上传任务。
         *
         * 用 REPLACE 而不是 KEEP：队列内容会变（新拍的样本要一起传），
         * 保留旧任务意味着新样本要等下一轮。任务本体很轻，
         * 重排一次的开销远小于「传漏一张图」的代价。
         */
        fun enqueue(context: Context) {
            val constraints = Constraints.Builder()
                // UNMETERED = 不计费网络，实际就是 WiFi/以太网。
                // 明确不用 CONNECTED：那会允许移动数据传图。
                .setRequiredNetworkType(NetworkType.UNMETERED)
                .setRequiresBatteryNotLow(true)
                .build()

            val request = OneTimeWorkRequestBuilder<UploadPendingWorker>()
                .setConstraints(constraints)
                .build()

            WorkManager.getInstance(context)
                .enqueueUniqueWork(NAME, ExistingWorkPolicy.REPLACE, request)
        }
    }
}
