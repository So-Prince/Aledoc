import { NextRequest, NextResponse } from "next/server";
import { proxyAuthenticatedRequest } from "@/lib/server-api";

type RouteContext = {
  params: Promise<{ path: string[] }>;
};

async function handleRequest(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const { path } = await context.params;
  const endpoint = path.join("/");
  const method = request.method.toUpperCase();

  let allowedMethods: string[] | null = null;

  if (endpoint === "mine") {
    allowedMethods = ["GET"];
  } else if (/^\d+\/patients$/.test(endpoint)) {
    allowedMethods = ["GET", "POST"];
  } else if (/^\d+\/members$/.test(endpoint)) {
    allowedMethods = ["POST"];
  } else if (/^\d+\/members\/\d+$/.test(endpoint)) {
    allowedMethods = ["DELETE"];
  } else if (/^\d+\/departments$/.test(endpoint)) {
    allowedMethods = ["GET", "POST"];
  } else if (/^\d+\/departments\/\d+$/.test(endpoint)) {
    allowedMethods = ["PATCH"];
  } else if (/^\d+\/departments\/\d+\/assignments$/.test(endpoint)) {
    allowedMethods = ["GET", "POST"];
  } else if (/^\d+\/departments\/\d+\/assignments\/\d+$/.test(endpoint)) {
    allowedMethods = ["DELETE"];
  }

  if (!allowedMethods || !allowedMethods.includes(method)) {
    return NextResponse.json(
      { detail: "Hospital route not found." },
      { status: 404 },
    );
  }

  return proxyAuthenticatedRequest(request, {
    backendPath: `/api/hospitals/${endpoint}`,
    allowedMethods,
    unavailableMessage: "Unable to connect to the hospital service.",
  });
}

export async function GET(request: NextRequest, context: RouteContext) {
  return handleRequest(request, context);
}

export async function POST(request: NextRequest, context: RouteContext) {
  return handleRequest(request, context);
}

export async function PATCH(request: NextRequest, context: RouteContext) {
  return handleRequest(request, context);
}

export async function DELETE(request: NextRequest, context: RouteContext) {
  return handleRequest(request, context);
}
