# Instant phone notifications (Firebase)

When a notification is created, for example "Payment voucher awaits your approval", the server sends it straight to the person's phones. It appears in the phone's notification panel within seconds, even when the app is closed.

Until the steps below are done, the apps still check for notifications every minute while open and about every five minutes in the background.

Firebase Cloud Messaging is free. You need a Google account for the council.

## 1. Create the Firebase project (once)

1. Go to https://console.firebase.google.com and sign in with the council's Google account.
2. Click **Create a project**.
   * Name it `Chipinge RDC`.
   * Google Analytics is not needed and can be turned off.
3. In the project, click the **Android** icon to add an app.
   * Package name: `zw.gov.chipingerdc.client`
   * Nickname: `Residents' app`
   * Click **Register app**. You can skip the remaining steps on that screen.
4. Add a second Android app the same way.
   * Package name: `zw.gov.chipingerdc.council`
   * Nickname: `Council app`

## 2. The apps' file: `google-services.json`

1. Open **Project settings** (the gear icon), then the **General** tab.
2. Under **Your apps**, select either Android app and click **google-services.json** to download it. One file covers both apps.
3. Put the file in the `mobile/` folder of the code, at `mobile/google-services.json`.
4. Build the apps again:

   ```bash
   cd mobile && ./gradlew :clientApp:assembleRelease :councilApp:assembleRelease
   ```

The build reads the file and turns instant notifications on. The file holds no passwords, so it can be committed with the code.

## 3. The server's key: service account

1. Open **Project settings**, then the **Service accounts** tab.
2. Click **Generate new private key**, then **Generate key**. A file such as `chipinge-rdc-firebase-adminsdk-xxxxx.json` is downloaded.
3. This file **is secret**. Do not commit it, email it or paste it anywhere.
4. Upload it to the server outside the code folder. On PythonAnywhere use the **Files** tab, for example `/home/crdc/firebase-service-account.json`.
5. In the server's `.env` file, add:

   ```
   FIREBASE_CREDENTIALS=/home/crdc/firebase-service-account.json
   ```

6. Install the packages (once), then reload the web app on the **Web** tab:

   ```bash
   pip install -r requirements.txt
   python manage.py migrate
   ```

## 4. Check that it works

1. Install the new app on a phone, sign in, and allow notifications when asked.
2. Open the system administration site at `/system-admin/`, then **Device tokens**. The phone should be listed against the person who signed in.
3. Do something that notifies that person, for example submit a payment voucher so the CEO is notified. It should appear on the CEO's phone within seconds.

## How it works

* The phone gets a Firebase token and sends it to the server with the app's normal sync. The server stores it in the Device tokens list.
* Every new notification is sent to the recipient's phones as a high-priority message. The app shows it in the notification panel; tapping it opens that notification in the app.
* A phone only shows notifications for the person currently signed in on it. If another person signs in on the same phone, the phone moves to that person.
* Phones that uninstalled the app are removed from the list automatically.
* If the server key is missing or Google cannot be reached, nothing breaks. The app keeps checking every few minutes.
