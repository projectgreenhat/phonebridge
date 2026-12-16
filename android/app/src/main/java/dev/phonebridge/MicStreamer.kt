package dev.phonebridge

import android.annotation.SuppressLint
import android.media.AudioFormat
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

    @SuppressLint("MissingPermission") // checked by BridgeService before micOn can become true
    private fun stream(s: Socket) {
        if (current !== s || s.isClosed) return
        val minBuf = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, RATE / 5 * 2))
        } catch (e: Exception) { Log.e(TAG, "mic: AudioRecord failed: ${e.message}"); closeQuietly(s); return }
        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            Log.e(TAG, "mic: AudioRecord not initialized"); rec.release(); closeQuietly(s); return
        }
        try {
            val out = DataOutputStream(BufferedOutputStream(s.getOutputStream(), 8192))
            out.write("PBAU".toByteArray()); out.writeInt(RATE); out.writeShort(1); out.writeShort(16); out.flush()
            rec.startRecording()
            Log.i(TAG, "mic: streaming")
            val buf = ByteArray(RATE / 50 * 2) // 20 ms
            while (running && svc.micOn && current === s) {
                val n = rec.read(buf, 0, buf.size)
                if (n < 0) { Log.e(TAG, "mic: read error $n"); break }
                if (n > 0) { out.write(buf, 0, n); out.flush() }
            }
        } catch (e: Exception) {
            Log.i(TAG, "mic: stream ended: ${e.message}")
        } finally {
            try { rec.stop() } catch (_: Exception) {}
            rec.release()
            closeQuietly(s)
            Log.i(TAG, "mic: stopped")
        }
    }
}
