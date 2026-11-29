# ---------- frontend ----------
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm test && npm run build

# ---------- backend ----------
FROM mcr.microsoft.com/dotnet/sdk:10.0 AS api
WORKDIR /src
COPY src/QuizTrainer.Api/QuizTrainer.Api.csproj src/QuizTrainer.Api/
RUN dotnet restore src/QuizTrainer.Api/QuizTrainer.Api.csproj
COPY src/ src/
RUN dotnet publish src/QuizTrainer.Api/QuizTrainer.Api.csproj -c Release -o /app --no-restore

# ---------- runtime ----------
FROM mcr.microsoft.com/dotnet/aspnet:10.0
# libgssapi: Npgsql probes for it on connect and logs an error when it is missing.
RUN apt-get update && apt-get install -y --no-install-recommends libgssapi-krb5-2 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=api /app ./
COPY --from=web /web/dist ./wwwroot
ENV ASPNETCORE_HTTP_PORTS=8080 \
    DataProtection__KeysPath=/data/keys
RUN mkdir -p /data/keys && chown -R app:app /data
USER app
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["dotnet", "QuizTrainer.Api.dll", "--healthcheck"]
ENTRYPOINT ["dotnet", "QuizTrainer.Api.dll"]
