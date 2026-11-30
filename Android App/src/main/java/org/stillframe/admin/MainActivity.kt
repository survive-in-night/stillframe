package org.stillframe.admin

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.webkit.*
import android.widget.Toast
import java.net.URL
import javax.net.ssl.HttpsURLConnection

class MainActivity : Activity() {
    private lateinit var view: WebView
    private val origin = URL(BuildConfig.SITE)
    private fun trusted(url: String) = runCatching {
        val u = URL(url)
        u.protocol == "https" && u.userInfo == null && u.host.equals(origin.host,true) &&
            (if (u.port < 0) 443 else u.port) == (if (origin.port < 0) 443 else origin.port)
    }.getOrDefault(false)
    private var picker: ValueCallback<Array<Uri>>? = null
    private var download: String? = null
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        view = WebView(this)
        setContentView(view)
        view.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
        }
        view.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest): Boolean {
                if (trusted(r.url.toString())) return false
                if (r.isForMainFrame && r.hasGesture() && r.url.scheme == "https")
                    runCatching { startActivity(Intent(Intent.ACTION_VIEW,r.url)) }
                return true
            }
            override fun onReceivedError(v: WebView,r: WebResourceRequest,e: WebResourceError) {
                if (r.isForMainFrame) AlertDialog.Builder(this@MainActivity).setMessage("Could not open the dashboard.")
                    .setPositiveButton("Retry") { _,_ -> view.loadUrl(BuildConfig.SITE+"/admin") }.show()
            }
        }
        view.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(v: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                picker?.onReceiveValue(null)
                picker = callback
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).setType("image/*")
                    .addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true)
                    .putExtra(Intent.EXTRA_MIME_TYPES,arrayOf("image/jpeg","image/png")),1)
                return true
            }
        }
        view.setDownloadListener { url,_,disposition,mime,_ ->
            if (trusted(url)) {
                download = url
                startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).setType(mime ?: "application/octet-stream")
                    .addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_TITLE,URLUtil.guessFileName(url,disposition,mime)),2)
            }
        }
        if (state==null || view.restoreState(state)==null) view.loadUrl(BuildConfig.SITE+"/admin")
    }
    override fun onSaveInstanceState(out: Bundle) { super.onSaveInstanceState(out); view.saveState(out) }
    override fun onActivityResult(code:Int,result:Int,data:Intent?) {
        super.onActivityResult(code,result,data)
        if (code==1) {
            val clip=data?.clipData
            picker?.onReceiveValue(if(result!=RESULT_OK) null else if(clip!=null) Array(clip.itemCount){clip.getItemAt(it).uri} else data?.data?.let{arrayOf(it)})
            picker=null
        }
        if(code==2) {
            val url=download;download=null
            val dest=data?.data
            if(result==RESULT_OK && dest!=null && url!=null) Thread {
                try {
                    val c=URL(url).openConnection() as HttpsURLConnection
                    try {
                        c.instanceFollowRedirects=false;c.connectTimeout=30000;c.readTimeout=600000
                        CookieManager.getInstance().getCookie(url)?.let { c.setRequestProperty("Cookie", it) }
                        check(c.responseCode==200)
                        c.inputStream.use { src -> requireNotNull(contentResolver.openOutputStream(dest)).use { src.copyTo(it,65536) } }
                    } finally { c.disconnect() }
                } catch(e:Exception) {
                    runCatching { android.provider.DocumentsContract.deleteDocument(contentResolver,dest) }
                    runOnUiThread { Toast.makeText(this,"Download interrupted",Toast.LENGTH_LONG).show() }
                }
            }.start()
        }
    }
    override fun onBackPressed() { if(view.canGoBack()) view.goBack() else super.onBackPressed() }
}

