package com.jerry.freealbum.domain

import android.database.Cursor
import androidx.sqlite.db.SupportSQLiteDatabase
import com.jerry.freealbum.data.catalogue.*
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.lang.reflect.Proxy
import java.sql.Connection
import java.sql.DriverManager

/** Executes the production migration and query builder against actual SQLite. */
class CatalogueDatabaseTest {
    @Test fun mobileSyncMigrationPreservesQuotesAndImportSource() = database { conn, db ->
        schema(conn,9)
        conn.createStatement().use { stmt ->
            stmt.execute("INSERT INTO catalogue_import VALUES(1,'baseline','today','today','desktop',3,0,2)")
        }
        MobileSyncMigration.FROM_9.migrate(db)
        conn.createStatement().use { stmt ->
            stmt.executeQuery("SELECT source,importId FROM catalogue_import WHERE albumId=1").use { rows ->
                assertTrue(rows.next()); assertEquals("file",rows.getString(1));assertEquals("baseline",rows.getString(2))
            }
            listOf("selection_order","selection_item").forEach { table ->
                stmt.executeQuery("PRAGMA table_info($table)").use { rows ->
                    var found=false
                    while(rows.next()) if(rows.getString("name")=="desktopJson") { found=true;assertEquals("''",rows.getString("dflt_value")) }
                    assertTrue(table,found)
                }
            }
        }
    }
    private fun database(block: (Connection,SupportSQLiteDatabase)->Unit) {
        DriverManager.getConnection("jdbc:sqlite::memory:").use {conn->
            val db=Proxy.newProxyInstance(SupportSQLiteDatabase::class.java.classLoader,arrayOf(SupportSQLiteDatabase::class.java)) {_,method,args->
                when(method.name) {
                    "execSQL" -> {
                        conn.prepareStatement(args!![0] as String).use {stmt->
                            (args.getOrNull(1) as? Array<*>)?.forEachIndexed {i,v->stmt.setObject(i+1,v)};stmt.execute()
                        };null
                    }
                    "query" -> {
                        val statement=conn.createStatement();val result=statement.executeQuery(args!![0] as String)
                        Proxy.newProxyInstance(Cursor::class.java.classLoader,arrayOf(Cursor::class.java)) {_,m,a->
                            when(m.name) {
                                "moveToNext"->result.next()
                                "getInt"->result.getInt((a!![0] as Int)+1)
                                "getString"->result.getString((a!![0] as Int)+1)
                                "close"->{result.close();statement.close();null}
                                else->error("Unexpected cursor method ${m.name}")
                            }
                        }
                    }
                    else->error("Unexpected db method ${method.name}")
                }
            } as SupportSQLiteDatabase
            block(conn,db)
        }
    }
    private fun schema(conn:Connection,version:Int) {
        val root=javaClass.getResourceAsStream("/catalogue180/schema$version.json")!!.bufferedReader().use {Json.parseToJsonElement(it.readText()).jsonObject}.obj("database")
        root.array("entities").forEach {raw->
            val entity=raw.jsonObject;val table=entity.text("tableName")
            conn.createStatement().use {it.execute(entity.text("createSql").replace("${'$'}{TABLE_NAME}",table))}
            entity.array("indices").forEach {ix->conn.createStatement().use {it.execute(ix.jsonObject.text("createSql").replace("${'$'}{TABLE_NAME}",table))}}
        }
    }
    private fun seedOld(conn:Connection) {
        val old=javaClass.getResourceAsStream("/catalogue180/schema5.json")!!.bufferedReader().use {Json.parseToJsonElement(it.readText()).jsonObject}.obj("database")
        listOf("album","product","pending_action","rate_override","selection_order","selection_item").forEach {table->
            val entity=old.array("entities").first {it.jsonObject.text("tableName")==table}.jsonObject
            val fields=entity.array("fields").map {it.jsonObject}
            val names=fields.joinToString(",") {it.text("columnName")}
            val values=fields.map {f->
                when(f.text("columnName")) {
                    "id","albumId","productId","orderId"->1
                    "specJson"->"{\"电压\":\"12V\",\"说明\":\"保留原文\"}"
                    "state"->"PENDING"
                    "payloadJson"->"{\"path\":\"uploads/keep.jpg\"}"
                    else->when(f.text("affinity")){"INTEGER"->0;"REAL"->1.0;else->"preserved"}
                }
            }
            conn.prepareStatement("INSERT INTO $table($names) VALUES(${fields.joinToString(","){"?"}})").use {stmt->values.forEachIndexed {i,v->stmt.setObject(i+1,v)};stmt.executeUpdate()}
        }
    }
    @Test fun migrationKeepsQueuedWorkRatesQuotesAndText() = database {conn,db->
        schema(conn,5);seedOld(conn);CatalogueMigration.FROM_5.migrate(db)
        listOf("album","product","pending_action","rate_override","selection_order","selection_item").forEach {table->
            conn.createStatement().use {stmt->stmt.executeQuery("SELECT COUNT(*) FROM $table").use {it.next();assertEquals(table,1,it.getInt(1))}}
        }
        conn.createStatement().use {stmt->stmt.executeQuery("SELECT state,payloadJson FROM pending_action").use {it.next();assertEquals("PENDING",it.getString(1));assertTrue(it.getString(2).contains("keep.jpg"))}}
        conn.createStatement().use {stmt->stmt.executeQuery("SELECT COUNT(*) FROM product_param").use {it.next();assertEquals(2,it.getInt(1))}}
        conn.createStatement().use {stmt->stmt.executeQuery("SELECT valueText,valueNum FROM product_param WHERE valueText='保留原文'").use {assertTrue(it.next());assertEquals("保留原文",it.getString(1));assertNull(it.getObject(2))}}
        conn.createStatement().use {stmt->stmt.executeQuery("SELECT pricingMode,dirty FROM product").use {it.next();assertEquals("per_variant",it.getString(1));assertEquals(0,it.getInt(2))}}
    }
    @Test fun migratedTablesMatchRoomSchema() = database {conn,db->
        schema(conn,5);CatalogueMigration.FROM_5.migrate(db)
        val expected=javaClass.getResourceAsStream("/catalogue180/schema6.json")!!.bufferedReader().use {Json.parseToJsonElement(it.readText()).jsonObject}.obj("database")
        expected.array("entities").forEach {raw->
            val e=raw.jsonObject;val table=e.text("tableName")
            if(table=="product_fts") return@forEach // FtsTableInfo validates columns and options, not SQL type/nullability.
            conn.createStatement().use {stmt->stmt.executeQuery("PRAGMA table_info('$table')").use {rows->
                val actual=mutableMapOf<String,Pair<String,Boolean>>()
                while(rows.next()) actual[rows.getString("name")]=rows.getString("type") to (rows.getInt("notnull")==1)
                e.array("fields").forEach {f->val field=f.jsonObject;assertEquals("$table.${field.text("columnName")}",field.text("affinity") to field.getValue("notNull").jsonPrimitive.boolean,actual[field.text("columnName")])}
            }}
        }
    }
    @Test fun offlineQuoteUpgradePreservesExistingDataAndAddsDurableSnapshots() = database {conn,db->
        schema(conn,5);seedOld(conn);CatalogueMigration.FROM_5.migrate(db)
        com.jerry.freealbum.data.quote.OfflineQuoteMigration.FROM_6.migrate(db)
        val expected=javaClass.getResourceAsStream("/catalogue180/schema7.json")!!.bufferedReader().use {Json.parseToJsonElement(it.readText()).jsonObject}.obj("database")
        val fields=expected.array("entities").first {it.jsonObject.text("tableName")=="offline_quote"}.jsonObject.array("fields").map {it.jsonObject}
        conn.createStatement().use {stmt->
            stmt.executeQuery("PRAGMA table_info('offline_quote')").use {r->
                val actual=mutableMapOf<String,Pair<String,Boolean>>()
                while(r.next())actual[r.getString("name")]=r.getString("type") to (r.getInt("notnull")==1)
                fields.forEach {f->assertEquals(f.text("affinity") to f.getValue("notNull").jsonPrimitive.boolean,actual[f.text("columnName")])}
            }
            stmt.execute("INSERT INTO offline_quote VALUES('q',1,'album','quote','client','note','CNY','date','date','[]')")
            stmt.execute("DELETE FROM product");stmt.execute("DELETE FROM album")
            stmt.executeQuery("SELECT COUNT(*) FROM offline_quote").use {it.next();assertEquals(1,it.getInt(1))}
            stmt.executeQuery("SELECT COUNT(*) FROM pending_action").use {it.next();assertEquals(1,it.getInt(1))}
            stmt.executeQuery("SELECT COUNT(*) FROM selection_order").use {it.next();assertEquals(1,it.getInt(1))}
        }
    }
    @Test fun customerLedgerMigrationPreservesQuotesAndCreatesCustomerArchive() = database {conn,db->
        conn.createStatement().use { it.execute("CREATE TABLE offline_quote (id TEXT NOT NULL PRIMARY KEY, albumId INTEGER NOT NULL, albumName TEXT NOT NULL, title TEXT NOT NULL, customer TEXT NOT NULL, note TEXT NOT NULL, currency TEXT NOT NULL, createdAt TEXT NOT NULL, updatedAt TEXT NOT NULL, linesJson TEXT NOT NULL)") }
        conn.createStatement().use { it.execute("INSERT INTO offline_quote VALUES ('pi-1', 4, '灯具图册', '历史 PI', '旧客户文字', '备注', 'USD', '2026-01-01', '2026-01-02', '[{\"snapshotMinCents\":12345}]')") }
        com.jerry.freealbum.data.quote.OfflineQuoteMigration.FROM_8.migrate(db)
        conn.createStatement().use { statement -> statement.executeQuery("SELECT id,customer,linesJson,customerId,archived FROM offline_quote").use { rows ->
            assertTrue(rows.next()); assertEquals("pi-1", rows.getString(1)); assertEquals("旧客户文字", rows.getString(2))
            assertEquals("[{\"snapshotMinCents\":12345}]", rows.getString(3)); assertNull(rows.getString(4)); assertEquals(0, rows.getInt(5))
        } }
        conn.createStatement().use { statement -> statement.executeQuery("PRAGMA table_info('quote_customer')").use { rows ->
            val names = mutableSetOf<String>(); while (rows.next()) names += rows.getString("name")
            assertTrue(names.containsAll(listOf("id", "name", "company", "bankDetails", "archived")))
        } }
    }
    @Test fun catalogueMetadataUpgradePreservesTagsAndCreatesAlbumMetadata() = database {conn,db->
        schema(conn,7)
        conn.createStatement().use { it.execute("INSERT INTO param_tag(albumId,id,name,aliases,dataType,unit,step,groupId,sortOrder,useCount,status,mergedTo) VALUES(1,'power','功率','[]','number','W',1,'',0,1,'active',NULL)") }
        com.jerry.freealbum.data.catalogue.CatalogueMetadataMigration.FROM_7.migrate(db)
        conn.createStatement().use {stmt->
            stmt.executeQuery("SELECT name,nameEn FROM param_tag WHERE albumId=1 AND id='power'").use {rows->
                assertTrue(rows.next());assertEquals("功率",rows.getString(1));assertEquals("",rows.getString(2))
            }
            stmt.execute("INSERT INTO catalogue_metadata VALUES(1,'{}','{}','','','',0)")
            stmt.executeQuery("SELECT albumJson,settingsJson,missingAssets FROM catalogue_metadata WHERE albumId=1").use {rows->
                assertTrue(rows.next());assertEquals("{}",rows.getString(1));assertEquals("{}",rows.getString(2));assertEquals(0,rows.getInt(3))
            }
        }
    }
    @Test fun sqlCombinesNumericRangesPricesAndTextForThousandProducts() = database {conn,db->
        schema(conn,6);CatalogueMigration.installSearchTriggers(db)
        val schema=javaClass.getResourceAsStream("/catalogue180/schema6.json")!!.bufferedReader().use {Json.parseToJsonElement(it.readText()).jsonObject}.obj("database")
        val e=schema.array("entities").first {it.jsonObject.text("tableName")=="product"}.jsonObject
        val fields=e.array("fields").map {it.jsonObject}
        conn.autoCommit=false
        conn.prepareStatement("INSERT INTO product(${fields.joinToString(","){it.text("columnName")}}) VALUES(${fields.joinToString(","){"?"}})").use {stmt->
            repeat(1000) {i->fields.forEachIndexed {j,f->val value:Any?=when(f.text("columnName")){
                "id"->i+1;"albumId"->1;"priceCents"->if(i%10==0)null else 12800
                "priceVisible"->1;"searchText"->if(i%2==0)"H7 lamp" else "H4 lamp";"pricingMode"->"per_variant"
                else->when(f.text("affinity")){"INTEGER"->0;"REAL"->0.0;else->""}};stmt.setObject(j+1,value)};stmt.addBatch()};stmt.executeBatch()
        }
        conn.createStatement().use {stmt->
            stmt.execute("INSERT INTO product_param SELECT id,'v','12V',12,NULL,NULL,'V',0 FROM product")
            stmt.execute("INSERT INTO product_param SELECT id,'k','6000K',6000,NULL,NULL,'K',1 FROM product")
        };conn.commit();conn.autoCommit=true
        val ast=QueryAst(listOf(TagFilter("v",valueNum=12.0),TagFilter("k",min=5500.0,max=6500.0)),listOf("H7"),PriceFilter(max=200.0))
        val query=CatalogueSearch.build(1,null,ast)
        val args=mutableMapOf<Int,Any?>()
        val program=Proxy.newProxyInstance(androidx.sqlite.db.SupportSQLiteProgram::class.java.classLoader,arrayOf(androidx.sqlite.db.SupportSQLiteProgram::class.java)){_,m,a->
            if(m.name.startsWith("bind"))args[a!![0] as Int]=if(m.name=="bindNull")null else a[1];null
        } as androidx.sqlite.db.SupportSQLiteProgram
        query.bindTo(program)
        val times=mutableListOf<Double>()
        repeat(30) {
            val start=System.nanoTime();conn.prepareStatement(query.sql).use {stmt->
                args.forEach {(k,v)->stmt.setObject(k,v)};stmt.executeQuery().use {rows->var count=0;while(rows.next())count++;assertEquals(400,count)}
            };times+=(System.nanoTime()-start)/1e6
        }
        val p95=times.sorted()[28];println("Desktop SQLite 1000-product query P95: $p95 ms (not Android device measurement)")
        assertTrue("Unexpected slow SQL: $p95",p95<150)
        conn.createStatement().use {it.execute("UPDATE product SET searchText='changed' WHERE id=1");it.executeQuery("SELECT COUNT(*) FROM product_fts WHERE product_fts MATCH 'changed'").use {r->r.next();assertEquals(1,r.getInt(1))}}
    }
}
