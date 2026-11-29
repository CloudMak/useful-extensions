namespace QuizTrainer.Api.Endpoints;

/// <summary>Error body: <c>{ "error": "code", "message": "...", "details": [...] }</c>. The UI translates by code.</summary>
public record ApiError(string Error, string Message, IReadOnlyList<string>? Details = null);

public static class Api
{
    public static IResult Error(int status, string code, string message, IReadOnlyList<string>? details = null) =>
        Results.Json(new ApiError(code, message, details), statusCode: status);

    public static IResult BadRequest(string code, string message, IReadOnlyList<string>? details = null) =>
        Error(StatusCodes.Status400BadRequest, code, message, details);

    public static IResult NotFound(string message = "Not found") => Error(StatusCodes.Status404NotFound, "not_found", message);

    public static IResult Conflict(string code, string message) => Error(StatusCodes.Status409Conflict, code, message);
}
