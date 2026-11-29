package com.jerry.freealbum

import android.app.Application
import androidx.room.Room
import androidx.work.Configuration
import com.jerry.freealbum.data.SecureStore
import com.jerry.freealbum.data.SyncEngine
import com.jerry.freealbum.data.db.AlbumDatabase
import com.jerry.freealbum.data.remote.SyncApi
import com.jerry.freealbum.data.repository.AlbumRepository
import com.jerry.freealbum.core.LocaleController
import com.jerry.freealbum.core.LocaleStore

/**
 * 应用容器。
 *
 * 不用 Hilt/Koin 的理由：本项目只有 6 个单例，引入 DI 框架带来的
 * 注解处理开销与构建时间增加，远超手工装配的成本。
 * 一个 [AppContainer] 足够，且启动路径完全可见 ——
 * 文档 §12 要求冷启动到画册列表 < 1.5s，少一层反射就少一分风险。
 */
class FreeAlbumApp : Application(), Configuration.Provider {

    lateinit var container: AppContainer
        private set

    /**
     * WorkManager 初始化配置。
     *
     * Manifest 移除默认 WorkManagerInitializer，由 WorkManager.getInstance(context)
     * 按需读取 [Configuration.Provider]，确保这里的配置实际生效。
     *
     * 之所以要接管：默认日志级别是 DEBUG，release 包里会把 WorkManager
     * 的内部调度日志全打进 logcat，既吵又可能带出任务参数。
     */
    override val workManagerConfiguration: Configuration
        get() = Configuration.Builder()
            .setMinimumLoggingLevel(
                if (BuildConfig.DEBUG) android.util.Log.DEBUG else android.util.Log.WARN
            )
            .build()

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}

class AppContainer(private val app: Application) {

    val database: AlbumDatabase by lazy {
        com.jerry.freealbum.data.catalogue.CatalogueMigration.backupBeforeUpgrade(app)
        Room.databaseBuilder(app, AlbumDatabase::class.java, "album.db")
            .addMigrations(com.jerry.freealbum.data.catalogue.CatalogueMigration.FROM_5)
            .addMigrations(com.jerry.freealbum.data.quote.OfflineQuoteMigration.FROM_6)
            .addMigrations(com.jerry.freealbum.data.catalogue.CatalogueMetadataMigration.FROM_7)
            .addMigrations(com.jerry.freealbum.data.quote.OfflineQuoteMigration.FROM_8)
            .addMigrations(com.jerry.freealbum.data.catalogue.MobileSyncMigration.FROM_9)
            .addCallback(object: androidx.room.RoomDatabase.Callback() {
                override fun onCreate(db: androidx.sqlite.db.SupportSQLiteDatabase) {
                    com.jerry.freealbum.data.catalogue.CatalogueMigration.installSearchTriggers(db)
                }
            })
            .build()
    }

    val secureStore: SecureStore by lazy { SecureStore(app) }

    val api: SyncApi by lazy { SyncApi(context = app) }

    /**
     * 语言控制器。
     *
     * 放在容器里而不是 ViewModel：语言是全局设置，
     * 切换时任何 ViewModel 都不需要重建（重建会丢页面状态）。
     */
    val localeController: LocaleController by lazy {
        LocaleController(app, LocaleStore(app))
    }

    val syncEngine: SyncEngine by lazy {
        SyncEngine(app, database, api, secureStore, catalogue).also { engine ->
            // 启动时把已保存的配对信息灌进客户端，冷启动无需网络交互即可用
            secureStore.pairTarget.value?.let { t ->
                api.configure(t.host, t.port, t.deviceToken)
            }
        }
    }

    val repository: AlbumRepository by lazy {
        AlbumRepository(app, database, api, syncEngine, secureStore)
    }

    val catalogue: com.jerry.freealbum.data.catalogue.CatalogueStore by lazy {
        com.jerry.freealbum.data.catalogue.CatalogueStore(app, database)
    }
    val offlineQuotes: com.jerry.freealbum.data.quote.OfflineQuoteStore by lazy {
        com.jerry.freealbum.data.quote.OfflineQuoteStore(database)
    }
}
