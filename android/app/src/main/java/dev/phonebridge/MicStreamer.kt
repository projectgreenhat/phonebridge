package dev.phonebridge

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log
import java.io.BufferedOutputStream
import java.io.DataOutputStream
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.Executors

/**
 * Streams 48 kHz mono s16 PCM to one PC client while the mic switch is on.
 * Only one AudioRecord exists at a time: sessions run on a single-thread executor.
 */
class MicStreamer(private val svc: BridgeService) {
    companion object { const val RATE = 48_000 }

    @Volatile private var running = false
    @Volatile private var generation = 0
    @Volatile private var current: Socket? = null
    private var server: ServerSocket? = null
    private val worker = Executors.newSingleThreadExecutor { r -> Thread(r, "pb-mic").apply { isDaemon = true } }

    fun start() {
        running = true
        server = acceptLoop("pb-audio", AUDIO_PORT, { running }) { s ->
            if (!readStreamToken(s, svc.token) || !svc.micOn) { closeQuietly(s); return@acceptLoop }
            val old = current
            current = s
            closeQuietly(old) // old session ends; the executor then runs the new one
            worker.execute { stream(s) }
        }
    }

    /** Called when the mic switch changes. Turning off ends the stream; the PC reconnects when it turns on. */
    fun onMicChanged(on: Boolean) { if (!on) closeQuietly(current) }

    fun stop() {
        running = false
        closeQuietly(server); closeQuietly(current)
        worker.shutdownNow()
    }

    /** Re-create the AudioRecord with the current micMode/micDevice, keeping the socket. */
    fun restartRecorder() { generation++ }

    @SuppressLint("MissingPermission") // checked by BridgeService before micOn can become true
    private fun createRecorder(): AudioRecord? {
        val mode = svc.micMode
        val device = svc.micDevice
        val source = if (mode == "raw") MediaRecorder.AudioSource.MIC else MediaRecorder.AudioSource.VOICE_COMMUNICATION
        val minBuf = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = try {
            AudioRecord(source, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                maxOf(minBuf, RATE / 5 * 2))
        } catch (e: Exception) { Log.e(TAG, "mic: AudioRecord failed: ${e.message}"); return null }
        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            Log.e(TAG, "mic: AudioRecord not initialized"); rec.release(); return null
        }
        if (device != "auto") {
            val am = svc.getSystemService(Context.AUDIO_SERVICE) as AudioManager
            val info = am.getDevices(AudioManager.GET_DEVICES_INPUTS).firstOrNull { it.address == device }
            if (info == null) Log.w(TAG, "mic: device '$device' not found, using default")
            else {
                val ok = rec.setPreferredDevice(info)
                Log.i(TAG, "mic: preferred device '$device' (type ${info.type}) set=$ok")
            }
        }
        Log.i(TAG, "mic: recorder mode=$mode device=$device")
        return rec
    }

    private fun stream(s: Socket) {
        if (current !== s || s.isClosed) return
        try {
            val out = DataOutputStream(BufferedOutputStream(s.getOutputStream(), 8192))
            out.write("PBAU".toByteArray()); out.writeInt(RATE); out.writeShort(1); out.writeShort(16); out.flush()
            val buf = ByteArray(RATE / 50 * 2) // 20 ms
            while (running && svc.micOn && current === s) {
                val gen = generation
                val rec = createRecorder() ?: break
                try {
                    rec.startRecording()
                    Log.i(TAG, "mic: streaming")
                    while (running && svc.micOn && current === s && generation == gen) {
                        val n = rec.read(buf, 0, buf.size)
                        if (n < 0) { Log.e(TAG, "mic: read error $n"); return }
                        if (n > 0) { out.write(buf, 0, n); out.flush() }
                    }
                } finally {
                    try { rec.stop() } catch (_: Exception) {}
                    rec.release()
                }
            }
        } catch (e: Exception) {
            Log.i(TAG, "mic: stream ended: ${e.message}")
        } finally {
            closeQuietly(s)
            Log.i(TAG, "mic: stopped")
        }
    }
}
