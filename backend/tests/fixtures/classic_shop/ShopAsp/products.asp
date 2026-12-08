<!--#include file="includes/common.inc"-->
<%
pageTitle = "Products"
Dim conn, rs, sql, cat
cat = Request.QueryString("cat")
Set conn = Server.CreateObject("ADODB.Connection")
conn.Open "Provider=SQLOLEDB;Data Source=(local);Initial Catalog=Shop;User ID=shop;Password=secret1"
sql = "SELECT Id, Name, Price FROM Products WHERE Category = '" & Request.QueryString("cat") & "' ORDER BY Name"
Set rs = Server.CreateObject("ADODB.Recordset")
rs.Open sql, conn, 3, 1
%>
<!--#include file="includes/header.inc"-->
<table>
<% Do While Not rs.EOF %>
  <tr><td><%= rs("Name") %></td><td><%= FormatPrice(rs("Price")) %></td></tr>
<% rs.MoveNext
Loop
rs.Close
Set rs = Nothing
conn.Close %>
</table>
<!--#include file="includes/footer.inc"-->
