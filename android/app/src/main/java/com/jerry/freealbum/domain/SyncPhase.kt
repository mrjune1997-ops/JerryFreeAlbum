package com.jerry.freealbum.domain

import com.jerry.freealbum.core.AppError

/**
 * 同步状态机。严格对应文档 §7.1 的图示，界面文案与颜色由它派生。
 *
 * 为什么不用「isLoading + errorMsg」两个布尔：
 * 状态图里 PAUSED 与 FAILED_DISK 都是「没在跑」，但用户的下一步完全不同
 * （点继续 vs 去清理空间）。用 sealed 类型强制 UI 穷举，漏一个编译不过。
 */
sealed interface SyncPhase {

    /** 未配对：首屏唯一动作是扫码。 */
    data object NotPaired : SyncPhase

    /** 空闲。lastSyncedAt == 0 表示从未同步过。 */
    data class Idle(val lastSyncedAt: Long, val upToDate: Boolean) : SyncPhase

    /** 正在同步。stage 用于区分「拉元数据」与「下图」，两者文案不同。 */
    data class Syncing(
        val albumId: Int,
        val albumName: String,
        val done: Int,
        val total: Int,
        val stage: SyncStage = SyncStage.IMAGES,
    ) : SyncPhase {
        val percent: Int
            get() = if (total <= 0) 0 else (done * 100 / total).coerceIn(0, 100)
    }

    /** 网络中断，已下载部分保留（文档 §8.2）。 */
    data class Paused(
        val albumId: Int,
        val albumName: String,
        val done: Int,
        val total: Int,
        val reason: String,
    ) : SyncPhase

    /** 存储不足，需要用户决策（文档 §8.3）。 */
    data class DiskFull(
        val albumId: Int,
        val neededBytes: Long,
        val freeBytes: Long,
    ) : SyncPhase

    /** 其他失败，可重试。 */
    data class Failed(val albumId: Int?, val error: AppError) : SyncPhase

    /** 待回传队列非空时叠加显示，不改变主状态。 */
    data class Uploading(val albumId: Int, val count: Int) : SyncPhase
}

enum class SyncStage {
    /** 拉 manifest / bundle 元数据 */
    META,

    /** 下载图片 */
    IMAGES,

    /** 回传待提交操作 */
    UPLOAD,
}

/**
 * 同步结果，供上层决定是否弹「有新版本」。
 *
 * 文档 §7.3：进入画册时若 revision 落后，**不静默替换**，
 * 而是提示「有新版本，立即更新？」——避免正在看的产品突然变。
 */
sealed interface SyncOutcome {
    data object UpToDate : SyncOutcome
    data class HasUpdate(val albumId: Int, val albumName: String, val revision: Int) : SyncOutcome
    data class Completed(val albumId: Int) : SyncOutcome
    data class Failed(val error: AppError) : SyncOutcome
    data object Aborted : SyncOutcome
}
