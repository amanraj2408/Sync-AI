import assert from "node:assert/strict";
import crypto from "node:crypto";
import { parseArgs } from "node:util";
import dotenv from "dotenv";

import {
  createNeonAuthClient,
  getCurrentUser,
  signUpWithEmail,
} from "../auth/neonAuthClient.mjs";

dotenv.config({ path: ".env.local", quiet: true });
dotenv.config({ path: ".env", quiet: true });

async function main() {
  const { values } = parseArgs({
    options: {
      email: { type: "string" },
      name: { type: "string" },
      password: { type: "string" },
    },
  });

  const auth = createNeonAuthClient();

  const suffix = crypto.randomBytes(6).toString("hex");
  const testEmail = (values.email || process.env.TEST_EMAIL || `synq-test-${suffix}@example.com`).trim();
  const testName = (values.name || process.env.TEST_NAME || "Synq Auth Smoke User").trim();
  const testPassword =
    values.password ||
    process.env.TEST_PASSWORD ||
    `Synq!${crypto.randomBytes(16).toString("base64url")}`;

  // 1. Sign up a real user in Neon Managed Better Auth.
  const signUpResult = await signUpWithEmail(auth, {
    email: testEmail,
    password: testPassword,
    name: testName,
  });
  assert.ok(signUpResult?.user?.id, "Expected created user ID from signUp.email");
  assert.equal(signUpResult.user.email, testEmail);

  // 2. Read the current user back from Neon Auth's active session.
  const currentUser = await getCurrentUser(auth);
  assert.ok(currentUser, "Expected active user from getSession()");
  assert.equal(currentUser.id, signUpResult.user.id);
  assert.equal(currentUser.email, testEmail);
  assert.equal(currentUser.name, testName);

  // 3. Sign out and verify session clears.
  const { error: signOutError } = await auth.signOut();
  assert.equal(signOutError, null, "Expected signOut() to succeed");

  const afterSignOut = await getCurrentUser(auth);
  assert.equal(afterSignOut, null, "Expected null user after signOut()");

  // Print only non-secret confirmation fields.
  console.log(
    JSON.stringify(
      {
        status: "ok",
        signed_up_user_id: currentUser.id,
        email: currentUser.email,
        name: currentUser.name,
        email_verified: Boolean(currentUser.emailVerified),
        session_roundtrip: "verified",
        signed_out_verified: true,
      },
      null,
      2
    )
  );
}

main().catch((err) => {
  console.error("Neon Auth signup test failed:", err.message);
  process.exit(1);
});
