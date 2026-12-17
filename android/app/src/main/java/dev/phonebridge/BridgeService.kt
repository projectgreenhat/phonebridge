package dev.phonebridge

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import android.media.AudioDeviceInfo
import android.media.AudioManager
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CopyOnWriteArrayList

/** Owns the mic/camera state and the three sockets. Runs as a foreground service. */
class BridgeService : Service() {
    companion object {
        const val ACTION_STOP = "dev.phonebridge.STOP"
        private const val CHANNEL = "bridge"
        private const val NOTIF_ID = 1

        @Volatile var instance: BridgeService? = null; private set
        /** UI listeners, always called on the main thread. */
        val listeners = CopyOnWriteArrayList<() -> Unit>()

        fun start(ctx: Context) {
            val i = Intent(ctx, BridgeService::class.java)
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
        }
    }

    @Volatile var micOn = false; private set
    @Volatile var camOn = false; private set
    @Volatile var facing = "back"; private set
    @Volatile var quality = "1080p"; private set
    @Volatile var zoom = 1.0f; private set
    @Volatile var exposure = 0; private set
    @Volatile var torch = false; private set
    @Volatile var micMode = "voice"; private set
    @Volatile var micDevice = "auto"; private set
    @Volatile var pcConnected = false; private set
    @Volatile var lastError: String? = null; private set
    @Volatile var token: String = ""; private set

    private val main = Handler(Looper.getMainLooper())
    private lateinit var control: ControlServer
    private lateinit var mic: MicStreamer
    private lateinit var cam: CamStreamer
    private var wakeLock: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val prefs = getSharedPreferences("bridge", MODE_PRIVATE)
        token = prefs.getString("token", "") ?: ""
        facing = prefs.getString("facing", "back") ?: "back"
        quality = if (prefs.getString("quality", "1080p") == "720p") "720p" else "1080p"
        micMode = if (prefs.getString("micMode", "voice") == "raw") "raw" else "voice"
        micDevice = prefs.getString("micDevice", "auto") ?: "auto"
        zoom = prefs.getFloat("zoom", 1.0f)
        exposure = prefs.getInt("exposure", 0)
        createChannel()
        goForeground()
        wakeLock = (getSystemService(POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "PhoneBridge:stream").apply { setReferenceCounted(false) }
        mic = MicStreamer(this).also { it.start() }
        cam = CamStreamer(this).also { it.loadCharacteristics(facing); it.start() }
        control = ControlServer(this).also { it.start() } // last: it reads mic/cam state
        instance = this
        Log.i(TAG, "service created (token set: ${token.isNotEmpty()})")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        goForeground()
        if (intent?.action == ACTION_STOP) { stopSelf(); return START_NOT_STICKY }
        intent?.getStringExtra("token")?.let { t ->
            if (t.length in 16..128 && t != token) {
                token = t
                getSharedPreferences("bridge", MODE_PRIVATE).edit().putString("token", t).apply()
                Log.i(TAG, "token updated from PC")
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        instance = null
        micOn = false; camOn = false
        control.stop(); mic.stop(); cam.stop()
        wakeLock?.let { if (it.isHeld) it.release() }
        notifyUi()
        super.onDestroy()
    }

    fun checkToken(t: String?) = tokenMatches(token, t)

    fun hasMicPerm() = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    fun hasCamPerm() = checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    // ---- state changes (from the phone UI or the PC) --------------------------------------

    @Synchronized fun setMic(on: Boolean) {
        if (on && !hasMicPerm()) { reportError("Microphone permission not granted: open PhoneBridge on the phone"); return }
        if (micOn == on) return
        micOn = on
        mic.onMicChanged(on)
        changed()
    }

    @Synchronized fun setCam(on: Boolean) {
        if (on && !hasCamPerm()) { reportError("Camera permission not granted: open PhoneBridge on the phone"); return }
        if (camOn == on) return
        camOn = on
        if (!on) torch = false
        cam.setEnabled(on)
        changed()
    }

    @Synchronized fun setFacing(f: String) {
        val nf = if (f == "front") "front" else "back"
        if (nf == facing) return
        facing = nf
        getSharedPreferences("bridge", MODE_PRIVATE).edit().putString("facing", nf).apply()
        torch = false
        cam.loadCharacteristics(nf)
        zoom = zoom.coerceIn(1.0f, cam.maxZoom)
        exposure = exposure.coerceIn(cam.exposureMin, cam.exposureMax)
        if (camOn) cam.restart()
        changed()
    }

    @Synchronized fun setQuality(q: String) {
        val nq = if (q == "720p") "720p" else "1080p"
        if (nq == quality) return
        quality = nq
        getSharedPreferences("bridge", MODE_PRIVATE).edit().putString("quality", nq).apply()
        if (camOn) { torch = false; cam.restart() }
        changed()
    }

    @Synchronized fun setMicMode(m: String) {
        val nm = if (m == "raw") "raw" else if (m == "voice") "voice" else return
        if (nm == micMode) return
        micMode = nm
        getSharedPreferences("bridge", MODE_PRIVATE).edit().putString("micMode", nm).apply()
        if (micOn) mic.restartRecorder()
        changed()
    }

    @Synchronized fun setMicDevice(d: String) {
        if (d != "auto" && d.isEmpty()) return
        if (d != "auto" && d !in micDevices()) return
        if (d == micDevice) return
        micDevice = d
        getSharedPreferences("bridge", MODE_PRIVATE).edit().putString("micDevice", d).apply()
        if (micOn) mic.restartRecorder()
        changed()
    }

    private fun micDevices(): List<String> {
        val am = getSystemService(AUDIO_SERVICE) as AudioManager
        // The back mic (AUDIO_DEVICE_IN_BACK_MIC) is exposed to apps as TYPE_BUILTIN_MIC with address "back".
        return am.getDevices(AudioManager.GET_DEVICES_INPUTS)
            .filter { it.type == AudioDeviceInfo.TYPE_BUILTIN_MIC }
            .map { it.address }.filter { it.isNotEmpty() }.distinct()
    }

    @Synchronized fun setTorch(on: Boolean) {
        if (on && !(camOn && cam.flashAvailable)) {
            reportError("Flash is only available on the back camera"); torch = false; return
        }
        if (torch == on) return
        torch = on
        cam.applySettings()
        changed()
    }

    @Synchronized fun setZoom(z: Float) {
        val nz = if (z.isNaN()) 1.0f else z.coerceIn(1.0f, cam.maxZoom)
        if (nz == zoom) return
        zoom = nz
        getSharedPreferences("bridge", MODE_PRIVATE).edit().putFloat("zoom", nz).apply()
        cam.applySettings()
        changed()
    }

    @Synchronized fun setExposure(e: Int) {
        val ne = e.coerceIn(cam.exposureMin, cam.exposureMax)
        if (ne == exposure) return
        exposure = ne
        getSharedPreferences("bridge", MODE_PRIVATE).edit().putInt("exposure", ne).apply()
        cam.applySettings()
        changed()
    }

    fun onPcConnected(c: Boolean) {
        pcConnected = c
        if (!c) {
            // PC gone: free the hardware so nothing records with nobody listening.
            setMic(false); setCam(false)
        }
        notifyUi()
    }

    fun onCamFormat() = control.sendState()
    fun torchAvailable() = cam.flashAvailable

    fun reportError(msg: String) {
        lastError = msg
        Log.w(TAG, msg)
        notifyUi()
    }

    fun stateJson(): JSONObject = JSONObject()
        .put("type", "state").put("v", 1)
        .put("mic", micOn).put("cam", camOn).put("facing", facing)
        .put("width", cam.size.width).put("height", cam.size.height).put("fps", CamStreamer.FPS)
        .put("sensorRotation", cam.sensorRotation)
        .put("orientation", cam.orientation)
        .put("micMode", micMode).put("micDevice", micDevice)
        .put("micDevices", JSONArray(micDevices()))
        .put("quality", quality).put("torch", torch).put("torchAvailable", cam.flashAvailable)
        .put("zoom", zoom.toDouble()).put("maxZoom", cam.maxZoom.toDouble())
        .put("exposure", exposure).put("exposureMin", cam.exposureMin).put("exposureMax", cam.exposureMax)
        .put("perms", JSONObject().put("mic", hasMicPerm()).put("cam", hasCamPerm()))
        .apply { lastError?.let { put("error", it) } }

    private fun changed() {
        lastError = null
        wakeLock?.let { if (micOn || camOn) { if (!it.isHeld) it.acquire() } else if (it.isHeld) it.release() }
        control.sendState()
        goForeground()
        notifyUi()
    }

    private fun notifyUi() = main.post { listeners.forEach { it() } }

    // ---- notification ---------------------------------------------------------------------

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            val ch = NotificationChannel(CHANNEL, "PhoneBridge", NotificationManager.IMPORTANCE_LOW)
            (getSystemService(NOTIFICATION_SERVICE) as NotificationManager).createNotificationChannel(ch)
        }
    }

    private fun goForeground() {
        val text = when {
            micOn && camOn -> "Mic on · Camera on"
            micOn -> "Mic on · Camera off"
            camOn -> "Mic off · Camera on"
            else -> if (pcConnected) "Connected · idle" else "Waiting for PC"
        }
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n: Notification = (if (Build.VERSION.SDK_INT >= 26) Notification.Builder(this, CHANNEL) else @Suppress("DEPRECATION") Notification.Builder(this))
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("PhoneBridge")
            .setContentText(text)
            .setContentIntent(open)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 30) {
            var type = 0
            if (hasMicPerm()) type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            if (hasCamPerm()) type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA
            if (type == 0) startForeground(NOTIF_ID, n) else startForeground(NOTIF_ID, n, type)
        } else {
            startForeground(NOTIF_ID, n)
        }
    }
}
