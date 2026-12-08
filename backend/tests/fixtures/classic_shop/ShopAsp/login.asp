<!--#include file="includes/common.inc"-->
<%
If Request.Form("user") <> "" Then
    Session("User") = Request.Form("user")
    Response.Redirect Request.QueryString("back")
End If
%>
<form method="post"><input name="user" /><button>Log in</button></form>
