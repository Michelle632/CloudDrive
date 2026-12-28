package me.naborajs.nsclouddrive.nishdrop

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.modules.core.DeviceEventManagerModule
import java.lang.reflect.Proxy

/**
 * Thin black-box wrapper over the external `nishdrop-core.aar` (`core/bridge`).
 *
 * Uses reflection so the Android app compiles cleanly even when `nishdrop-core.aar`
 * has not yet been dropped into `android/libs/nishdrop-core.aar`. Once the AAR is
 * present, all calls delegate directly to the public gomobile contract:
 *   - Bridge.newSession(configJSON, listener)
 *   - session.sendFiles(filesJSON)
 *   - session.receiveFiles(codeOrUrl, outputDir)
 *   - session.requestFiles(outputDir)
 *   - session.pause() / resume() / cancel()
 */
class NishDropP2PModule(
  private val reactContext: ReactApplicationContext
) : ReactContextBaseJavaModule(reactContext) {

  private var activeSession: Any? = null

  override fun getName(): String = "NishDropP2P"

  private fun findBridgeClass(): Class<*>? = try {
    Class.forName("bridge.Bridge")
  } catch (_: Throwable) {
    null
  }

  private fun emitEvent(eventJson: String) {
    try {
      val params = Arguments.createMap().apply {
        putString("eventJSON", eventJson)
      }
      reactContext
        .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
        .emit("NishDropP2PEvent", params)
    } catch (_: Throwable) {
      // Ignore if JS bridge is tearing down
    }
  }

  @ReactMethod
  fun addListener(eventName: String) {
    // Required by React Native NativeEventEmitter
  }

  @ReactMethod
  fun removeListeners(count: Double) {
    // Required by React Native NativeEventEmitter
  }

  @ReactMethod
  fun isAarAvailable(promise: Promise) {
    promise.resolve(findBridgeClass() != null)
  }

  @ReactMethod
  fun newSession(configJSON: String, promise: Promise) {
    try {
      val bridgeCls = findBridgeClass()
        ?: run {
          promise.reject("NISHDROP_AAR_MISSING", "nishdrop-core.aar is not bundled in this build.")
          return
        }
      // Cancel any existing session before replacing to avoid leaked native handles.
      activeSession?.let { prev ->
        try {
          prev.javaClass.getMethod("cancel").invoke(prev)
        } catch (_: Throwable) {
          // ignore
        }
        activeSession = null
      }
      val listenerCls = Class.forName("bridge.EventListener")
      val listenerProxy = Proxy.newProxyInstance(
        listenerCls.classLoader,
        arrayOf(listenerCls)
      ) { _, method, args ->
        if (method.name == "onEvent" && args != null && args.isNotEmpty()) {
          emitEvent(args[0]?.toString() ?: "{}")
        }
        null
      }
      val newSessionMethod = bridgeCls.getMethod("newSession", String::class.java, listenerCls)
      activeSession = newSessionMethod.invoke(null, configJSON, listenerProxy)
      promise.resolve(true)
    } catch (t: Throwable) {
      promise.reject("NISHDROP_SESSION_ERR", t.message ?: "Failed to create NishDrop session.", t)
    }
  }

  @ReactMethod
  fun sendFiles(filesJSON: String, promise: Promise) {
    invokeSession("sendFiles", arrayOf(String::class.java), arrayOf(filesJSON), promise)
  }

  @ReactMethod
  fun receiveFiles(codeOrUrl: String, outputDir: String, promise: Promise) {
    invokeSession(
      "receiveFiles",
      arrayOf(String::class.java, String::class.java),
      arrayOf(codeOrUrl, outputDir),
      promise
    )
  }

  @ReactMethod
  fun requestFiles(outputDir: String, promise: Promise) {
    invokeSession("requestFiles", arrayOf(String::class.java), arrayOf(outputDir), promise)
  }

  @ReactMethod
  fun pause(promise: Promise) {
    invokeSession("pause", emptyArray(), emptyArray(), promise)
  }

  @ReactMethod
  fun resume(promise: Promise) {
    invokeSession("resume", emptyArray(), emptyArray(), promise)
  }

  @ReactMethod
  fun cancel(promise: Promise) {
    invokeSession("cancel", emptyArray(), emptyArray(), promise)
    activeSession = null
  }

  private fun invokeSession(
    methodName: String,
    paramTypes: Array<Class<*>>,
    args: Array<Any>,
    promise: Promise
  ) {
    try {
      val sess = activeSession
        ?: run {
          promise.reject("NISHDROP_NO_SESSION", "No active NishDrop session.")
          return
        }
      val m = sess.javaClass.getMethod(methodName, *paramTypes)
      m.invoke(sess, *args)
      promise.resolve(true)
    } catch (t: Throwable) {
      promise.reject("NISHDROP_CALL_ERR", t.message ?: "Failed calling $methodName.", t)
    }
  }
}
