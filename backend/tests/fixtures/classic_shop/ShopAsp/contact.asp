<!--#include file="includes/common.inc"-->
<%
pageTitle = "Contact"
Dim errors, name, email, topic, d, k
Set d = Server.CreateObject("Scripting.Dictionary")
d.Add "order", "An order"
d.Add "other", "Something else"
errors = ""
If Request.ServerVariables("REQUEST_METHOD") = "POST" Then
    name = Trim(Request.Form("name"))
    email = Request.Form("email")
    topic = Request.Form("topic")
    If name = "" Then errors = errors & "<li>Name is required.</li>"
    If InStr(email, "@") = 0 Then errors = errors & "<li>Enter a valid email.</li>"
    If errors = "" Then
        Select Case topic
            Case "order"
                Session("LastTopic") = "orders"
            Case Else
                Session("LastTopic") = "general"
        End Select
        Set mailer = Server.CreateObject("Corner.Mailer")
        mailer.Subject = "Contact from " & name
        On Error Resume Next
        mailer.Send email, d.Item(topic)
        On Error GoTo 0
        Session("User") = name
        Response.Redirect "thanks.asp?topic=" & Server.URLEncode(topic)
    End If
End If
%>
<!--#include file="includes/header.inc"-->
<h1>Contact us</h1>
<% If errors <> "" Then %><ul class="errors"><%= errors %></ul><% End If %>
<form method="post" action="contact.asp">
  <input name="name" value="<%= Server.HTMLEncode(name & "") %>" />
  <input name="email" value="<%= Server.HTMLEncode(email & "") %>" />
  <select name="topic">
  <% For Each k In d.Keys %>
    <option value="<%= k %>"><%= d(k) %></option>
  <% Next %>
  </select>
  <button type="submit">Send</button>
</form>
<!--#include file="includes/footer.inc"-->
