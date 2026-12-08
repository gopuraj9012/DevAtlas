<%
Const SHIPPING = 4.5
Dim pageTitle

Function FormatPrice(amount)
    If IsNull(amount) Or IsEmpty(amount) Then
        FormatPrice = "-"
    Else
        FormatPrice = FormatCurrency(amount, 2)
    End If
End Function

Function Greeting(name)
    Dim h
    h = Hour(Now)
    If Trim(name & "") = "" Then name = "guest"
    Greeting = "Hello, " & Server.HTMLEncode(name)
End Function

Sub RequireLogin()
    If Session("User") = "" Then
        Response.Redirect "login.asp?back=" & Server.URLEncode(Request.ServerVariables("SCRIPT_NAME"))
    End If
End Sub
%>
