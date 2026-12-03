package zw.gov.chipingerdc.shared.api

import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.forms.formData
import io.ktor.client.request.forms.submitFormWithBinaryData
import io.ktor.http.Headers
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import io.ktor.serialization.kotlinx.json.json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import zw.gov.chipingerdc.shared.data.Session
import zw.gov.chipingerdc.shared.model.AppJson
import zw.gov.chipingerdc.shared.model.AppKind
import zw.gov.chipingerdc.shared.model.LoginRequest
import zw.gov.chipingerdc.shared.model.LoginResponse
import zw.gov.chipingerdc.shared.model.Me
import zw.gov.chipingerdc.shared.model.OperationDto
import zw.gov.chipingerdc.shared.model.PullRequest
import zw.gov.chipingerdc.shared.model.PullResponse
import zw.gov.chipingerdc.shared.model.PushRequest
import zw.gov.chipingerdc.shared.model.PushResponse
import zw.gov.chipingerdc.shared.model.RefreshRequest
import zw.gov.chipingerdc.shared.model.RefreshResponse
import zw.gov.chipingerdc.shared.model.RegisterRequest

/** The server rejected the credentials / the session has expired: the user must log in again. */
class AuthExpiredException(message: String = "Your session has expired. Please log in again.") : Exception(message)

const val SERVER_DOWN = "The council system is temporarily unavailable. Please try again later."
const val TRY_AGAIN = "The request could not be completed. Please try again."

/** The server answered with an error the user should see (validation, permission ...). */
class ApiException(message: String, val status: Int) : Exception(message)

class ApiClient(private val session: Session, private val app: AppKind) {
    private val http = HttpClient {
        install(ContentNegotiation) { json(AppJson) }
        install(HttpTimeout) {
            requestTimeoutMillis = 60_000
            connectTimeoutMillis = 15_000
        }
        expectSuccess = false
    }

    private fun url(path: String) = "${session.baseUrl}/api/v1/$path"

    private fun HttpRequestBuilder.common() {
        header("X-Client-App", app.apiName)
        contentType(ContentType.Application.Json)
    }

    private suspend fun errorMessage(resp: HttpResponse): String {
        val status = resp.status.value
        // Faults on the council system, throttling and missing records get fixed, plain wording – never codes or raw text.
        if (status >= 500) return SERVER_DOWN
        if (status == 429) return "Too many attempts. Please wait a moment and try again."
        if (status == 404) return "The requested record could not be found."
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        val obj = runCatching { AppJson.parseToJsonElement(text) as JsonObject }.getOrNull()
        val message = when {
            obj == null -> ""
            obj["detail"] != null -> plainMessages(obj["detail"]!!)
            else -> plainMessages(obj["errors"] ?: obj)
        }
        return message.ifBlank {
            when (status) {
                403 -> "You do not have permission to perform this action."
                409 -> "This record has already been processed."
                else -> "The information provided is not valid. Please check and try again."
            }
        }
    }

    /** {"amount": ["Enter a number."], "phone": ["Required."]} -> "Enter a number. Required." (no field names or JSON). */
    private fun plainMessages(e: kotlinx.serialization.json.JsonElement): String = when (e) {
        is JsonObject -> e.values.joinToString(" ") { plainMessages(it) }
        is kotlinx.serialization.json.JsonArray -> e.joinToString(" ") { plainMessages(it) }
        is kotlinx.serialization.json.JsonNull -> ""
        is kotlinx.serialization.json.JsonPrimitive -> e.content
        else -> ""
    }.trim()

    /** Authenticated call with one automatic token refresh on 401. */
    private suspend fun authed(block: suspend (token: String) -> HttpResponse): HttpResponse {
        val token = session.accessToken ?: refresh()
        var resp = block(token)
        if (resp.status == HttpStatusCode.Unauthorized) {
            resp = block(refresh())
        }
        if (resp.status == HttpStatusCode.Unauthorized) throw AuthExpiredException()
        if (!resp.status.isSuccess()) throw ApiException(errorMessage(resp), resp.status.value)
        return resp
    }

    private suspend fun refresh(): String {
        val rt = session.refreshToken ?: throw AuthExpiredException()
        val resp = http.post(url("auth/refresh/")) { common(); setBody(RefreshRequest(rt)) }
        if (!resp.status.isSuccess()) throw AuthExpiredException()
        val body: RefreshResponse = resp.body()
        session.updateTokens(body.access, body.refresh)
        return body.access
    }

    suspend fun login(username: String, password: String): LoginResponse {
        val resp = http.post(url("auth/login/")) { common(); setBody(LoginRequest(username.trim(), password, app.apiName)) }
        if (!resp.status.isSuccess()) {
            val msg = errorMessage(resp)
            throw ApiException(if (resp.status.value == 401) (if (app == AppKind.COUNCIL) "Incorrect username, password or access code." else "Incorrect username or password.") else msg, resp.status.value)
        }
        return resp.body()
    }

    suspend fun register(req: RegisterRequest): Me {
        val resp = http.post(url("auth/register/")) { common(); setBody(req) }
        if (!resp.status.isSuccess()) throw ApiException(errorMessage(resp), resp.status.value)
        return resp.body()
    }

    suspend fun changePassword(old: String, new: String) {
        val resp = authed { t ->
            http.post(url("auth/password/")) { common(); bearer(t); setBody(kotlinx.serialization.json.buildJsonObject {
                put("old_password", kotlinx.serialization.json.JsonPrimitive(old)); put("new_password", kotlinx.serialization.json.JsonPrimitive(new)) }) }
        }
        if (!resp.status.isSuccess()) throw ApiException(errorMessage(resp), resp.status.value)
        // The server signs out every other device and gives this one fresh tokens.
        runCatching { resp.body<RefreshResponse>() }.getOrNull()?.let { session.updateTokens(it.access, it.refresh) }
    }

    suspend fun me(): Me = authed { t -> http.get(url("me/")) { common(); bearer(t) } }.body()

    suspend fun pull(cursors: Map<String, String>, limit: Int = 500): PullResponse =
        authed { t -> http.post(url("sync/pull/")) { common(); bearer(t); setBody(PullRequest(cursors, limit)) } }.body()

    suspend fun push(deviceId: String, ops: List<OperationDto>): PushResponse =
        authed { t -> http.post(url("sync/push/")) { common(); bearer(t); setBody(PushRequest(deviceId, ops)) } }.body()

    suspend fun postJson(path: String, body: JsonObject): JsonObject =
        authed { t -> http.post(url(path)) { common(); bearer(t); setBody(body) } }.body()

    suspend fun getJson(path: String): JsonObject = authed { t -> http.get(url(path)) { common(); bearer(t) } }.body()

    /** Multipart upload (e.g. a building plan file). Needs a connection. */
    suspend fun uploadFile(path: String, field: String, fileName: String, bytes: ByteArray, mime: String,
                           extra: Map<String, String> = emptyMap()): JsonObject =
        authed { t ->
            http.submitFormWithBinaryData(url(path), formData {
                extra.forEach { (k, v) -> append(k, v) }
                append(field, bytes, Headers.build {
                    append(HttpHeaders.ContentType, mime)
                    append(HttpHeaders.ContentDisposition, "filename=\"${fileName.replace("\"", "")}\"")
                })
            }) { header("X-Client-App", app.apiName); bearer(t) }
        }.body()

    private fun HttpRequestBuilder.bearer(token: String) = header(HttpHeaders.Authorization, "Bearer $token")
}
