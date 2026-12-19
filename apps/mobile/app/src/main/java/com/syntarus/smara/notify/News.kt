package com.syntarus.smara.notify

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ProcessLifecycleOwner
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import com.syntarus.smara.BuildConfig
import com.syntarus.smara.MainActivity
import com.syntarus.smara.R
import com.syntarus.smara.SmaraApplication
import com.syntarus.smara.data.ApiError
import com.syntarus.smara.ui.plain
import kotlinx.coroutines.launch
import java.util.concurrent.TimeUnit

/** Telling the person that Smara wrote, while the app is closed. */
object News {
    private const val CHANNEL = "messages"
    private const val NOTE = 1
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    fun channel(context: Context) {
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "Messages from Smara", NotificationManager.IMPORTANCE_HIGH),
        )
    }

    /** Without a push the app looks by itself; Android allows that about every 15 minutes, less often while the phone sleeps. */
    fun watch(context: Context) = WorkManager.getInstance(context).enqueueUniquePeriodicWork(
        "news", ExistingPeriodicWorkPolicy.KEEP, PeriodicWorkRequestBuilder<NewsWorker>(15, TimeUnit.MINUTES).setConstraints(online).build(),
    )

    fun lookNow(context: Context) = WorkManager.getInstance(context).enqueueUniqueWork(
        "news-now", ExistingWorkPolicy.APPEND_OR_REPLACE,
        OneTimeWorkRequestBuilder<NewsWorker>().setConstraints(online).setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST).build(),
    )

    fun stop(context: Context) {
        WorkManager.getInstance(context).cancelUniqueWork("news")
        clear(context)
    }

    fun clear(context: Context) = context.getSystemService(NotificationManager::class.java).cancel(NOTE)

    fun show(context: Context, text: String, count: Int) {
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val open = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val note = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_mark)
            .setColor(0xFF2FA866.toInt())
            .setContentTitle(if (count > 1) "Smara · $count new messages" else "Smara")
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text.take(600)))
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)          // a locked screen shows no words if the person hides them
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
        context.getSystemService(NotificationManager::class.java).notify(NOTE, note)
    }

    /** Firebase is set up only when this build has its ids. Returns whether it is. */
    fun pushReady(context: Context): Boolean {
        if (BuildConfig.FCM_PROJECT.isBlank() || BuildConfig.FCM_APP_ID.isBlank() || BuildConfig.FCM_API_KEY.isBlank()) return false
        if (FirebaseApp.getApps(context).isEmpty()) {
            FirebaseApp.initializeApp(context, FirebaseOptions.Builder().setProjectId(BuildConfig.FCM_PROJECT).setApplicationId(BuildConfig.FCM_APP_ID)
                .setApiKey(BuildConfig.FCM_API_KEY).setGcmSenderId(BuildConfig.FCM_SENDER).build())
        }
        return true
    }

    fun registerPush(context: Context) {
        if (!pushReady(context)) return
        FirebaseMessaging.getInstance().token.addOnSuccessListener { address -> tell(context, address) }
    }

    fun tell(context: Context, address: String) {
        val app = context.applicationContext as SmaraApplication
        if (app.session.token.value != null) app.scope.launch { runCatching { app.api.push(address) } }
    }
}

class NewsWorker(context: Context, parameters: WorkerParameters) : CoroutineWorker(context, parameters) {
    override suspend fun doWork(): Result {
        val app = applicationContext as SmaraApplication
        if (app.session.token.value == null) return Result.success()
        if (ProcessLifecycleOwner.get().lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) return Result.success()      // they are looking at it
        return try {
            val before = app.session.seen
            val fresh = app.api.updates(before, busy = false, waitS = 0).messages
            app.session.seen = fresh.maxOfOrNull { it.id } ?: before
            val theirs = fresh.filter { !it.mine && it.channel == "app" }        // what went to WhatsApp or Telegram already rang there
            if (before > 0 && theirs.isNotEmpty()) News.show(applicationContext, plain(theirs.last().text), theirs.size)
            Result.success()
        } catch (error: ApiError) {
            if (error.signedOut) { app.session.signOut(); Result.success() } else Result.retry()
        }
    }
}

class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) = News.lookNow(this).let { }
    override fun onNewToken(token: String) = News.tell(this, token)
}
